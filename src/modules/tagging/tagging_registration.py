"""Valida, registra, atualiza e exclui testes de etiquetagem."""

import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import cast

from psycopg import Error
from psycopg.errors import ForeignKeyViolation, UniqueViolation

from src.infra.db_handler import DbRow
from src.modules.tagging.models import (
    MAX_APPROVAL_NUMBER_LENGTH,
    MAX_DOCUMENT_LENGTH,
    MAX_EMAIL_LENGTH,
    MAX_ENTITY_NAME_LENGTH,
    MAX_LABEL_LENGTH,
    MAX_LOCATION_LENGTH,
    MAX_OTHER_EQUIPMENT_LENGTH,
    MAX_PHONE_LENGTH,
    OTHER_EQUIPMENT_TYPE,
    AttachmentUpload,
    Entity,
    Responsible,
    TaggingError,
    TaggingFiscal,
    TaggingFormData,
    TaggingFrequency,
    TaggingLabel,
    TaggingRecord,
    TaggingTest,
)
from src.modules.tagging.tagging_attachments import TaggingAttachments
from src.modules.tagging.tagging_handler import TaggingHandler

_MAX_INTEGER = 2_147_483_647  # Limite do tipo INTEGER do PostgreSQL.
# Abertura do formulário aceita como DH_CRIACAO; fora disso vale o momento da gravação.
_MAX_FORM_AGE = timedelta(hours=12)
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# Perfis cujo documento tem formato e dígitos verificadores conhecidos. O CNPJ
# pode ter letras nas 12 primeiras posições (CNPJ alfanumérico, desde julho de
# 2026); os 2 verificadores são sempre dígitos.
_DOCUMENT_FORMATS = {
    "PF": ("CPF", re.compile(r"[0-9]{11}")),
    "PJ": ("CNPJ", re.compile(r"[0-9A-Z]{12}[0-9]{2}")),
}
# Pontuação aceita na digitação do CPF/CNPJ e removida antes de gravar.
# Perfil de entidade em que a própria pessoa é a responsável (CO_PERFIL).
_PERSON_PROFILE = "PF"
_DOCUMENT_PUNCTUATION = re.compile(r"[.\-/\s]")
_LABEL = re.compile(r"[0-9]+")


class TaggingRegistration:
    """Aplica as regras do teste e etiquetagem e grava pelo TaggingHandler.

    A autorização (equipe do evento, coordenador ou admin) é conferida pela
    rota antes de chamar esta classe.

    Args:
        None.

    Returns:
        TaggingRegistration: Fluxo de cadastro, sem estado próprio.
    """

    def register(
        self,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
    ) -> tuple[int, int]:
        """Valida e grava um teste novo com entidade, etiquetas, emissões e fiscais.

        Os anexos são gravados na pasta antes do banco; se o banco falhar, os
        arquivos são apagados.

        Args:
            data (TaggingFormData): Valores recebidos do formulário.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário, lidas
                pelo TaggingHandler.
            uploads (Sequence[AttachmentUpload]): Documentos e evidências enviados.

        Returns:
            tuple[int, int]: ID_TESTE_ETIQUETAGEM gravado e ID_ENTIDADE usada.

        Raises:
            TaggingError: Se os dados forem inválidos ou o banco falhar.
        """
        attachments = TaggingAttachments()
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            record = self._validate(data, event_id, team, options, handler, None)
            files = attachments.validate(uploads, kept=0)
            stored = attachments.store_files(files)
            try:
                return handler.insert_test(replace(record, attachments=tuple(stored)))
            except BaseException:
                attachments.discard(stored)
                raise

    def update(
        self,
        test_id: int,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        uploads: Sequence[AttachmentUpload] = (),
    ) -> None:
        """Valida e atualiza um teste, substituindo as tabelas anexas.

        Os anexos gravados ficam, exceto os marcados para exclusão, cujos
        arquivos só são apagados depois que o banco confirma; os novos se somam.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            data (TaggingFormData): Valores recebidos do formulário.
            event_id (int): Evento do teste.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário, lidas
                pelo TaggingHandler.
            uploads (Sequence[AttachmentUpload]): Documentos e evidências novos.

        Returns:
            None.

        Raises:
            TaggingError: Se os dados forem inválidos, o teste não existir mais
                ou o banco falhar.
        """
        attachments = TaggingAttachments()
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            record = self._validate(data, event_id, team, options, handler, test_id)
            saved = {
                cast(int, row["ID_TESTE_ETIQUETAGEM_ANEXO"]): cast(
                    str, row["TX_REFERENCIA_ARQUIVO"]
                )
                for row in handler.list_attachments(test_id)
            }
            removed = attachments.parse_removed(data.removed_attachment_ids, saved)
            files = attachments.validate(uploads, kept=len(saved) - len(removed))
            stored = attachments.store_files(files)
            record = replace(
                record, attachments=tuple(stored), removed_attachment_ids=removed
            )
            try:
                found = handler.update_test(test_id, record)
            except BaseException:
                attachments.discard(stored)
                raise
        if not found:
            attachments.discard(stored)
            raise TaggingError("O teste não existe mais.")
        attachments.discard(saved[item] for item in removed)

    def delete(self, test_id: int) -> None:
        """Exclui o teste, suas tabelas anexas e os arquivos dos anexos.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            None.

        Raises:
            TaggingError: Se o teste não existir mais ou o banco falhar.
        """
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            references = [
                cast(str, row["TX_REFERENCIA_ARQUIVO"])
                for row in handler.list_attachments(test_id)
            ]
            found = handler.delete_test(test_id)
        if not found:
            raise TaggingError("O teste não existe mais.")
        TaggingAttachments().discard(references)

    # --- Validação ---

    def _validate(
        self,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: TaggingHandler,
        test_id: int | None,
    ) -> TaggingRecord:
        """Confere todos os campos e monta o registro a gravar.

        Args:
            data (TaggingFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (TaggingHandler): Handler para conferir entidades,
                responsáveis e lotes.
            test_id (int | None): Teste em edição, ou None na inclusão.

        Returns:
            TaggingRecord: Teste validado.

        Raises:
            TaggingError: Na primeira regra violada.
        """
        location = self._required(
            data.location, "Informe o local do teste.", MAX_LOCATION_LENGTH
        )
        fiscal_ids = self._validate_fiscais(data.fiscal_ids, team)
        entity_id, entity = self._validate_entity(data, options, handler)
        if entity.profile == _PERSON_PROFILE:
            responsibles = self._validate_own_responsible(data, entity)
        else:
            responsibles = self._validate_responsibles(
                data, event_id, entity_id, handler
            )
        type_approved = self._choice(
            data.type_approved, {"0", "1"}, "Informe se o equipamento é homologado."
        )
        approval_number = None
        if type_approved == "1":
            approval_number = self._required(
                data.approval_number,
                "Informe o número de homologação do equipamento.",
                MAX_APPROVAL_NUMBER_LENGTH,
            )
        equipment_type = self._choice(
            data.equipment_type,
            self._values(options["equipment_types"], "CO_TIPO_EQUIPAMENTO"),
            "Escolha o tipo de equipamento.",
        )
        equipment_type_other = None
        if equipment_type == OTHER_EQUIPMENT_TYPE:
            equipment_type_other = self._required(
                data.equipment_type_other,
                "Informe qual é o tipo de equipamento.",
                MAX_OTHER_EQUIPMENT_LENGTH,
            )
        test = TaggingTest(
            event_id=event_id,
            location=location,
            equipment_type=equipment_type,
            quantity=self._validate_quantity(data.quantity),
            type_approved=int(type_approved),
            license=self._choice(
                data.license,
                self._values(options["licenses"], "CO_LICENCA"),
                "Escolha a licença.",
            ),
            permission=self._choice(
                data.permission,
                self._values(options["permissions"], "CO_PERMISSAO"),
                "Escolha a permissão das etiquetas.",
            ),
            notes=data.notes.strip() or None,
            approval_number=approval_number,
            equipment_type_other=equipment_type_other,
            created_at=self._parse_opened_at(data.opened_at),
        )
        codes = self._parse_labels(data.labels)
        if len(codes) != test.quantity:
            plural = "etiqueta" if test.quantity == 1 else "etiquetas"
            raise TaggingError(
                f"Informe {test.quantity} {plural}, uma por equipamento. "
                f"Foram informadas {len(codes)}."
            )
        labels = self._validate_labels(
            codes, event_id, test.permission, options, handler, test_id
        )
        return TaggingRecord(
            test=test,
            entity_id=entity_id,
            entity=None if entity_id is not None else entity,
            responsibles=responsibles,
            frequencies=self._validate_frequencies(data, options),
            labels=labels,
            fiscais=tuple(TaggingFiscal(fiscal) for fiscal in fiscal_ids),
        )

    @staticmethod
    def _required(value: str, message: str, limit: int) -> str:
        """Exige um texto preenchido dentro do limite da coluna.

        Args:
            value (str): Valor recebido.
            message (str): Mensagem para o campo vazio.
            limit (int): Tamanho máximo.

        Returns:
            str: Texto sem espaços nas pontas.

        Raises:
            TaggingError: Se estiver vazio ou longo demais.
        """
        text = value.strip()
        if not text:
            raise TaggingError(message)
        if len(text) > limit:
            raise TaggingError(f"{message.rstrip('.')} com até {limit} caracteres.")
        return text

    @staticmethod
    def _optional(value: str, label: str, limit: int) -> str | None:
        """Aceita um texto opcional dentro do limite da coluna.

        Args:
            value (str): Valor recebido.
            label (str): Nome do campo na mensagem.
            limit (int): Tamanho máximo.

        Returns:
            str | None: Texto sem espaços nas pontas, ou None se vazio.

        Raises:
            TaggingError: Se for longo demais.
        """
        text = value.strip()
        if len(text) > limit:
            raise TaggingError(f"{label} deve ter até {limit} caracteres.")
        return text or None

    @staticmethod
    def _choice(value: str, allowed: Collection[str], message: str) -> str:
        """Exige um valor da lista apresentada no formulário.

        Args:
            value (str): Valor recebido.
            allowed (Collection[str]): Valores aceitos.
            message (str): Mensagem para valor ausente ou desconhecido.

        Returns:
            str: O valor recebido.

        Raises:
            TaggingError: Se o valor não estiver na lista.
        """
        if value not in allowed:
            raise TaggingError(message)
        return value

    @staticmethod
    def _values(rows: list[DbRow], column: str) -> set[str]:
        """Lista os valores válidos de uma lista do formulário.

        Args:
            rows (list[DbRow]): Linhas lidas pelo TaggingHandler.
            column (str): Coluna enviada pelo formulário, como `CO_LICENCA`.

        Returns:
            set[str]: Valores como texto, para comparar com o formulário.
        """
        return {str(row[column]) for row in rows}

    @staticmethod
    def _validate_fiscais(values: list[str], team: Collection[int]) -> tuple[int, ...]:
        """Exige ao menos um fiscal, todos da equipe do evento.

        Args:
            values (list[str]): IDs recebidos.
            team (Collection[int]): IDs da equipe do evento.

        Returns:
            tuple[int, ...]: IDs únicos em ordem crescente.

        Raises:
            TaggingError: Se não houver fiscal ou algum não for da equipe.
        """
        try:
            ids = {int(value) for value in values}
        except ValueError as error:
            raise TaggingError("Um dos fiscais informados é inválido.") from error
        if not ids:
            raise TaggingError("Informe ao menos um fiscal envolvido no teste.")
        if not ids <= set(team):
            raise TaggingError(
                "Só fiscais da equipe do evento podem participar do teste."
            )
        return tuple(sorted(ids))

    def _validate_entity(
        self,
        data: TaggingFormData,
        options: Mapping[str, list[DbRow]],
        handler: TaggingHandler,
    ) -> tuple[int | None, Entity]:
        """Confere a entidade escolhida na busca ou os dados da nova.

        Uma entidade nova não pode repetir o CPF/CNPJ de outra do mesmo perfil:
        nesse caso o usuário deve escolhê-la na busca, evitando cadastros
        duplicados. Documento estrangeiro não tem formato garantido e não é
        comparado. Os contatos ficam nos responsáveis, não na entidade.

        Args:
            data (TaggingFormData): Valores recebidos.
            options (Mapping[str, list[DbRow]]): Perfis válidos.
            handler (TaggingHandler): Handler para ler entidades.

        Returns:
            tuple[int | None, Entity]: ID da entidade escolhida (None se for
                nova) e seus dados; da escolhida, como estão no banco.

        Raises:
            TaggingError: Se a entidade não existir ou algum dado for inválido.
        """
        if data.entity_id.strip():
            try:
                entity_id = int(data.entity_id)
            except ValueError as error:
                raise TaggingError("A entidade escolhida é inválida.") from error
            row = None
            if 0 < entity_id <= _MAX_INTEGER:
                row = handler.get_entity(entity_id)
            if row is None:
                raise TaggingError(
                    "A entidade escolhida não existe mais. Busque-a novamente."
                )
            return entity_id, Entity(
                profile=row["CO_PERFIL"],
                name=row["NO_ENTIDADE"],
                document=row["CO_DOCUMENTO"],
            )

        profile = self._choice(
            data.entity_profile,
            self._values(options["profiles"], "CO_PERFIL"),
            "Escolha o perfil da entidade.",
        )
        name = self._required(
            data.entity_name,
            "Informe o nome ou a razão social da entidade.",
            MAX_ENTITY_NAME_LENGTH,
        )
        document = self._validate_document(data.entity_document, profile)
        if document and profile in _DOCUMENT_FORMATS:
            existing = handler.get_entity_by_document(profile, document)
            if existing is not None:
                raise TaggingError(
                    f"O documento {document} já pertence à entidade "
                    f"{existing['NO_ENTIDADE']}. "
                    'Escolha-a em "Buscar entidade cadastrada".'
                )
        return None, Entity(profile=profile, name=name, document=document)

    def _validate_own_responsible(
        self, data: TaggingFormData, entity: Entity
    ) -> tuple[Responsible, ...]:
        """Monta o responsável da entidade pessoa física: ela mesma.

        Nome e CPF vêm da entidade; o contato, de `own_phone` e `own_email`.
        As listas `responsible_*` são ignoradas. Se a pessoa já estiver
        cadastrada (o CPF a identifica), o contato informado atualiza o dela.

        Args:
            data (TaggingFormData): Valores recebidos.
            entity (Entity): Dados da entidade, nova ou escolhida.

        Returns:
            tuple[Responsible, ...]: A própria pessoa.

        Raises:
            TaggingError: Se faltar o CPF ou o contato for inválido.
        """
        if not entity.document:
            raise TaggingError(
                f"Informe o CPF de {entity.name}: na pessoa física, "
                "ela mesma é a responsável."
            )
        phone, email = self._validate_contact(
            data.own_phone, data.own_email, entity.name
        )
        return (
            Responsible(
                name=entity.name, document=entity.document, phone=phone, email=email
            ),
        )

    def _validate_responsibles(
        self,
        data: TaggingFormData,
        event_id: int,
        entity_id: int | None,
        handler: TaggingHandler,
    ) -> tuple[Responsible, ...]:
        """Confere a lista de responsáveis: pessoas já cadastradas e novas.

        A entidade precisa de ao menos um responsável no evento: um da lista
        ou um já vinculado (entidade cadastrada). A mesma pessoa não pode
        aparecer duas vezes, nem pelo ID nem pelo documento.

        Args:
            data (TaggingFormData): Valores recebidos.
            event_id (int): Evento do teste.
            entity_id (int | None): Entidade escolhida, ou None se for nova.
            handler (TaggingHandler): Handler para ler responsáveis.

        Returns:
            tuple[Responsible, ...]: Responsáveis validados, com `id` os já
                cadastrados.

        Raises:
            TaggingError: Se faltar responsável ou algum dado for inválido.
        """
        rows = (
            data.responsible_ids,
            data.responsible_names,
            data.responsible_documents,
            data.responsible_foreign,
            data.responsible_phones,
            data.responsible_emails,
        )
        if len({len(values) for values in rows}) != 1:
            raise TaggingError(
                "Os responsáveis chegaram incompletos. Adicione-os novamente."
            )
        people: list[Responsible] = []
        for person_id, name, document, foreign, phone, email in zip(*rows):
            if person_id.strip():
                person = self._validate_known_responsible(
                    person_id, name, phone, email, handler
                )
            else:
                person = self._validate_responsible(
                    name, document, foreign, phone, email
                )
            if person.id is not None and any(item.id == person.id for item in people):
                raise TaggingError(f"{person.name} foi informado duas vezes.")
            if person.document and any(
                (item.document, item.foreign) == (person.document, person.foreign)
                for item in people
            ):
                raise TaggingError(
                    f"O documento {person.document} foi informado em dois responsáveis."
                )
            people.append(person)

        if not people and (
            entity_id is None or not handler.list_responsibles(event_id, entity_id)
        ):
            raise TaggingError("Informe ao menos um responsável pela entidade.")
        return tuple(people)

    def _validate_known_responsible(
        self,
        person_id: str,
        name: str,
        phone: str,
        email: str,
        handler: TaggingHandler,
    ) -> Responsible:
        """Confere uma pessoa já cadastrada, com nome e contato corrigidos.

        O documento não muda: é o que identifica a pessoa, e vem do banco.

        Args:
            person_id (str): ID_RESPONSAVEL recebido.
            name (str): Nome, talvez corrigido.
            phone (str): Telefone, talvez corrigido.
            email (str): E-mail, talvez corrigido.
            handler (TaggingHandler): Handler para ler a pessoa.

        Returns:
            Responsible: Pessoa com `id`, documento do banco e dados recebidos.

        Raises:
            TaggingError: Se a pessoa não existir ou algum dado for inválido.
        """
        try:
            number = int(person_id)
        except ValueError as error:
            raise TaggingError("Um dos responsáveis escolhidos é inválido.") from error
        row = None
        if 0 < number <= _MAX_INTEGER:
            row = handler.get_responsible(number)
        if row is None:
            raise TaggingError(
                "Um dos responsáveis escolhidos não existe mais. Recarregue a página."
            )
        text = self._required(
            name, "Informe o nome do responsável.", MAX_ENTITY_NAME_LENGTH
        )
        phone_text, address = self._validate_contact(phone, email, text)
        return Responsible(
            name=text,
            document=row["CO_DOCUMENTO"],
            foreign=row["IC_ESTRANGEIRO"],
            phone=phone_text,
            email=address,
            id=number,
        )

    def _validate_responsible(
        self, name: str, document: str, foreign: str, phone: str, email: str
    ) -> Responsible:
        """Confere um responsável novo.

        Brasileiro informa CPF; estrangeiro, passaporte ou outra identificação.

        Args:
            name (str): Nome.
            document (str): CPF ou documento estrangeiro.
            foreign (str): "1" se o documento é estrangeiro, "0" se CPF.
            phone (str): Telefone.
            email (str): E-mail.

        Returns:
            Responsible: Responsável validado.

        Raises:
            TaggingError: Se algum dado for inválido.
        """
        text = self._required(
            name, "Informe o nome do responsável.", MAX_ENTITY_NAME_LENGTH
        )
        is_foreign = self._choice(
            foreign, {"0", "1"}, f"Informe se {text} tem documento estrangeiro."
        )
        if is_foreign == "1":
            code = self._required(
                document,
                f"Informe o passaporte ou outro documento de {text}.",
                MAX_DOCUMENT_LENGTH,
            )
        else:
            code = self._validate_document(document, "PF")
            if code is None:
                raise TaggingError(f"Informe o CPF de {text}.")
        phone_text, address = self._validate_contact(phone, email, text)
        return Responsible(
            name=text,
            document=code,
            foreign=int(is_foreign),
            phone=phone_text,
            email=address,
        )

    def _validate_contact(
        self, phone: str, email: str, name: str
    ) -> tuple[str | None, str | None]:
        """Confere o telefone e o e-mail de um responsável; ambos opcionais.

        Args:
            phone (str): Telefone.
            email (str): E-mail.
            name (str): Nome do responsável, para a mensagem de erro.

        Returns:
            tuple[str | None, str | None]: Telefone e e-mail, None se vazios.

        Raises:
            TaggingError: Se o e-mail for inválido ou algum valor longo demais.
        """
        address = self._optional(email, "O e-mail", MAX_EMAIL_LENGTH)
        if address and not _EMAIL.fullmatch(address):
            raise TaggingError(f"Informe um e-mail válido para {name}.")
        return self._optional(phone, "O telefone", MAX_PHONE_LENGTH), address

    def _validate_document(self, value: str, profile: str) -> str | None:
        """Confere o CPF (PF) ou o CNPJ (PJ); documento estrangeiro é livre.

        Args:
            value (str): Documento digitado, com ou sem pontuação.
            profile (str): Perfil da entidade; "PF" também confere o CPF de
                um responsável.

        Returns:
            str | None: CPF/CNPJ sem pontuação e em maiúsculas, o texto para
                estrangeiro, ou None se vazio.

        Raises:
            TaggingError: Se o CPF/CNPJ for inválido ou o texto for longo demais.
        """
        if profile not in _DOCUMENT_FORMATS:
            return self._optional(value, "O documento", MAX_DOCUMENT_LENGTH)
        kind, pattern = _DOCUMENT_FORMATS[profile]
        code = _DOCUMENT_PUNCTUATION.sub("", value).upper()
        if not code:
            return None
        if (
            not pattern.fullmatch(code)
            or len(set(code)) == 1
            or not self._check_digits(code)
        ):
            raise TaggingError(f"O {kind} informado é inválido. Confira os dígitos.")
        return code

    @staticmethod
    def _check_digits(code: str) -> bool:
        """Confere os dois dígitos verificadores de um CPF ou CNPJ.

        No CNPJ alfanumérico cada caractere vale o código ASCII menos 48: os
        dígitos valem eles mesmos e as letras de A (17) a Z (42).

        Args:
            code (str): CPF (11 dígitos) ou CNPJ (14 caracteres).

        Returns:
            bool: True se os dígitos verificadores conferem.
        """
        for position in (len(code) - 2, len(code) - 1):
            body = code[:position]
            if len(code) == 11:
                weights = range(position + 1, 1, -1)
            else:
                # CNPJ: pesos de 2 a 9 da direita para a esquerda, recomeçando em 2.
                weights = [(index % 8) + 2 for index in range(position)][::-1]
            total = sum(
                (ord(char) - 48) * weight for char, weight in zip(body, weights)
            )
            check = 0 if total % 11 < 2 else 11 - total % 11
            if int(code[position]) != check:
                return False
        return True

    @staticmethod
    def _validate_quantity(value: str) -> int:
        """Exige uma quantidade inteira positiva.

        Args:
            value (str): Quantidade recebida.

        Returns:
            int: Quantidade.

        Raises:
            TaggingError: Se não for um inteiro entre 1 e o limite do banco.
        """
        try:
            quantity = int(value)
        except ValueError as error:
            raise TaggingError("Informe a quantidade de equipamentos.") from error
        if not 0 < quantity <= _MAX_INTEGER:
            raise TaggingError("A quantidade de equipamentos deve ser maior que zero.")
        return quantity

    @staticmethod
    def _parse_labels(values: list[str]) -> tuple[str, ...]:
        """Lê as etiquetas afixadas, sem vazias nem repetidas.

        A etiqueta é gravada como impressa no rolo, com os zeros à esquerda
        (ex.: "00015"), por isso só dígitos são aceitos.

        Args:
            values (list[str]): Números recebidos.

        Returns:
            tuple[str, ...]: Etiquetas na ordem recebida.

        Raises:
            TaggingError: Se alguma etiqueta for longa demais ou não for numérica.
        """
        labels: list[str] = []
        for value in values:
            label = value.strip()
            if len(label) > MAX_LABEL_LENGTH:
                raise TaggingError(
                    f"A etiqueta {label[:MAX_LABEL_LENGTH]}… passa de "
                    f"{MAX_LABEL_LENGTH} caracteres."
                )
            if label and not _LABEL.fullmatch(label):
                raise TaggingError(
                    f"A etiqueta {label} deve ter só números, como impressa no rolo."
                )
            if label and label not in labels:
                labels.append(label)
        return tuple(labels)

    @staticmethod
    def _validate_labels(
        codes: tuple[str, ...],
        event_id: int,
        permission: str,
        options: Mapping[str, list[DbRow]],
        handler: TaggingHandler,
        test_id: int | None,
    ) -> tuple[TaggingLabel, ...]:
        """Liga cada etiqueta ao lote da permissão escolhida em que ela cai.

        Valem os lotes do evento e, se ele estiver em um grupo, os do grupo
        inteiro, mas só os da permissão do teste: é ela que define a faixa de
        números aceita. Nenhuma etiqueta pode estar em outro teste.

        Args:
            codes (tuple[str, ...]): Etiquetas lidas por `_parse_labels`.
            event_id (int): Evento do teste.
            permission (str): CO_PERMISSAO escolhida no formulário.
            options (Mapping[str, list[DbRow]]): Permissões, para as mensagens.
            handler (TaggingHandler): Handler para ler lotes e etiquetas usadas.
            test_id (int | None): Teste em edição, ou None na inclusão.

        Returns:
            tuple[TaggingLabel, ...]: Etiquetas com o lote de cada uma.

        Raises:
            TaggingError: Se o evento não tiver lotes da permissão, uma
                etiqueta cair fora deles ou já estiver em uso.
        """
        names = {
            str(row["CO_PERMISSAO"]): str(row["DE_PERMISSAO"])
            for row in options["permissions"]
        }
        all_batches = handler.list_label_batches(event_id)
        if not all_batches:
            raise TaggingError(
                "O evento não tem lote de etiquetas cadastrado. "
                "Peça a um administrador para cadastrá-lo."
            )
        batches = [row for row in all_batches if row["CO_PERMISSAO"] == permission]
        if not batches:
            raise TaggingError(
                "O evento não tem lote de etiquetas com a permissão "
                f"{names.get(permission, permission)}."
            )
        labels: list[TaggingLabel] = []
        for code in codes:
            batch = TaggingRegistration._find_batch(batches, int(code))
            if batch is None:
                other = TaggingRegistration._find_batch(all_batches, int(code))
                if other is None:
                    raise TaggingError(
                        f"A etiqueta {code} não pertence a nenhum lote deste evento."
                    )
                found = str(other["CO_PERMISSAO"])
                raise TaggingError(
                    f"A etiqueta {code} é de um lote {names.get(found, found)}, "
                    f"e o teste está como {names.get(permission, permission)}."
                )
            labels.append(TaggingLabel(code, cast(int, batch["ID_LOTE_ETIQUETA"])))

        used = TaggingRegistration.find_used_labels(
            [int(label.code) for label in labels], all_batches, handler, test_id
        )
        if used:
            listed = ", ".join(
                f"{row['CO_ETIQUETA']} (teste {row['ID_TESTE_ETIQUETAGEM']})"
                for row in used[:5]
            )
            raise TaggingError(
                f"A etiqueta {used[0]['CO_ETIQUETA']} já foi usada no teste "
                f"{used[0]['ID_TESTE_ETIQUETAGEM']}."
                if len(used) == 1
                else f"Etiquetas já usadas em outros testes: {listed}"
                + ("…" if len(used) > 5 else ".")
            )
        return tuple(labels)

    @staticmethod
    def find_used_labels(
        numbers: list[int],
        batches: list[DbRow],
        handler: TaggingHandler,
        test_id: int | None,
    ) -> list[DbRow]:
        """Procura, pelo número, etiquetas já gravadas em outros testes.

        A comparação é numérica: "015" e "15" são a mesma etiqueta. Valem
        todos os lotes que servem ao evento, de qualquer permissão: entre eles
        o número não se repete.

        Args:
            numbers (list[int]): Números das etiquetas informadas.
            batches (list[DbRow]): Lotes lidos por list_label_batches.
            handler (TaggingHandler): Handler para ler as etiquetas gravadas.
            test_id (int | None): Teste em edição, ou None na inclusão.

        Returns:
            list[DbRow]: `ID_LOTE_ETIQUETA`, `CO_ETIQUETA` e
                `ID_TESTE_ETIQUETAGEM` das etiquetas repetidas, em ordem
                numérica.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        wanted = set(numbers)
        batch_ids = {
            cast(int, batch["ID_LOTE_ETIQUETA"])
            for number in wanted
            if (batch := TaggingRegistration._find_batch(batches, number))
        }
        rows = handler.list_used_labels(sorted(batch_ids), test_id)
        used = [
            row
            for row in rows
            if str(row["CO_ETIQUETA"]).isdigit()
            and int(str(row["CO_ETIQUETA"])) in wanted
        ]
        return sorted(used, key=lambda row: int(str(row["CO_ETIQUETA"])))

    @staticmethod
    def _find_batch(batches: list[DbRow], number: int) -> DbRow | None:
        """Procura o lote cuja numeração contém o número.

        Args:
            batches (list[DbRow]): Lotes com NU_INICIAL e NU_FINAL.
            number (int): Número da etiqueta.

        Returns:
            DbRow | None: O lote, ou None se o número não cair em nenhum.
        """
        return next(
            (
                row
                for row in batches
                if cast(int, row["NU_INICIAL"]) <= number <= cast(int, row["NU_FINAL"])
            ),
            None,
        )

    def _validate_frequencies(
        self, data: TaggingFormData, options: Mapping[str, list[DbRow]]
    ) -> tuple[TaggingFrequency, ...]:
        """Confere as emissões de RF, montadas a partir das três listas.

        Args:
            data (TaggingFormData): Valores recebidos.
            options (Mapping[str, list[DbRow]]): Tipos de aplicação.

        Returns:
            tuple[TaggingFrequency, ...]: Emissões sem repetição de frequência e
                largura.

        Raises:
            TaggingError: Se as listas não andarem juntas ou um valor for inválido.
        """
        rows = (data.frequencies, data.bandwidths, data.application_type_ids)
        if len({len(values) for values in rows}) != 1:
            raise TaggingError(
                "As emissões de RF chegaram incompletas. Adicione-as novamente."
            )
        application_types = self._values(
            options["application_types"], "ID_TIPO_APLICACAO"
        )
        frequencies: list[TaggingFrequency] = []
        for frequency, bandwidth, application_type_id in zip(*rows):
            emission = TaggingFrequency(
                frequency=self._parse_measure(
                    frequency,
                    "Informe a frequência em MHz, maior que zero.",
                ),
                bandwidth=self._parse_measure(
                    bandwidth,
                    "Informe a largura de banda em kHz, maior que zero.",
                ),
                application_type_id=int(
                    self._choice(
                        application_type_id,
                        application_types,
                        "Escolha o tipo de aplicação de cada emissão.",
                    )
                ),
            )
            if any(
                (item.frequency, item.bandwidth)
                == (emission.frequency, emission.bandwidth)
                for item in frequencies
            ):
                raise TaggingError(
                    f"A emissão de {emission.frequency} MHz foi informada duas vezes."
                )
            frequencies.append(emission)
        return tuple(frequencies)

    @staticmethod
    def _parse_measure(value: str, message: str) -> Decimal:
        """Converte uma medida positiva, sem limite de casas decimais.

        Vale para a frequência (MHz) e a largura de banda (kHz), ambas NUMERIC.

        Args:
            value (str): Valor recebido, com ponto ou vírgula decimal.
            message (str): Mensagem para valor inválido.

        Returns:
            Decimal: Valor maior que zero.

        Raises:
            TaggingError: Se o valor for inválido.
        """
        try:
            number = Decimal(value.strip().replace(",", "."))
        except InvalidOperation as error:
            raise TaggingError(message) from error
        if not number.is_finite() or number <= 0:
            raise TaggingError(message)
        return number

    @staticmethod
    def _parse_opened_at(value: str) -> datetime | None:
        """Usa o momento de abertura do formulário como DH_CRIACAO, se plausível.

        Args:
            value (str): Data e hora ISO 8601 com fuso, enviada pela página.

        Returns:
            datetime | None: O momento recebido, ou None (padrão do banco) se
                ausente, sem fuso, no futuro ou antigo demais.
        """
        try:
            opened = datetime.fromisoformat(value)
        except ValueError:
            return None
        if opened.tzinfo is None:
            return None
        now = datetime.now(opened.tzinfo)
        if not now - _MAX_FORM_AGE <= opened <= now + timedelta(minutes=1):
            return None
        return opened

    @staticmethod
    @contextmanager
    def _translate_db_error() -> Iterator[None]:
        """Traduz falhas do banco em mensagens para o formulário.

        Args:
            None.

        Returns:
            Iterator[None]: Contexto da operação.

        Raises:
            TaggingError: Se o banco rejeitar a gravação.
        """
        try:
            yield
        except UniqueViolation as error:
            raise TaggingError(
                "Uma etiqueta ou um documento acabou de ser gravado em outro "
                "cadastro. Confira os dados e tente novamente."
            ) from error
        except ForeignKeyViolation as error:
            raise TaggingError(
                "Um dos valores escolhidos não existe mais. "
                "Recarregue a página e tente novamente."
            ) from error
        except Error as error:
            raise TaggingError(
                "Não foi possível gravar o teste no banco de dados.", unavailable=True
            ) from error
