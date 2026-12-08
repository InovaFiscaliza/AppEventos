"""Valida, registra, atualiza e exclui testes de etiquetagem."""

import re
from collections.abc import Collection, Iterator, Mapping
from contextlib import closing, contextmanager
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from psycopg import Error
from psycopg.errors import ForeignKeyViolation

from src.infra.db_handler import DbRow
from src.modules.tagging.models import (
    MAX_DESCRIPTION_LENGTH,
    MAX_DOCUMENT_LENGTH,
    MAX_EMAIL_LENGTH,
    MAX_ENTITY_NAME_LENGTH,
    MAX_LABEL_LENGTH,
    MAX_LOCATION_LENGTH,
    MAX_PHONE_LENGTH,
    Entity,
    TaggingError,
    TaggingFiscal,
    TaggingFormData,
    TaggingFrequency,
    TaggingLabel,
    TaggingRecord,
    TaggingTest,
)
from src.modules.tagging.tagging_handler import TaggingHandler

_MAX_INTEGER = 2_147_483_647  # Limite do tipo INTEGER do PostgreSQL.
_MAX_NUMERIC = Decimal("999999999.999")  # Limite de NUMERIC(12, 3).
# Abertura do formulário aceita como DH_CRIACAO; fora disso vale o momento da gravação.
_MAX_FORM_AGE = timedelta(hours=12)
_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# Perfis cujo documento tem formato e dígitos verificadores conhecidos.
_DOCUMENT_DIGITS = {"PF": 11, "PJ": 14}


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
    ) -> tuple[int, int]:
        """Valida e grava um teste novo com entidade, etiquetas, emissões e fiscais.

        Args:
            data (TaggingFormData): Valores recebidos do formulário.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário, lidas
                pelo TaggingHandler.

        Returns:
            tuple[int, int]: ID_TESTE_ETIQUETAGEM gravado e ID_ENTIDADE usada.

        Raises:
            TaggingError: Se os dados forem inválidos ou o banco falhar.
        """
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            record = self._validate(data, event_id, team, options, handler)
            return handler.insert_test(record)

    def update(
        self,
        test_id: int,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
    ) -> None:
        """Valida e atualiza um teste, substituindo as tabelas anexas.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.
            data (TaggingFormData): Valores recebidos do formulário.
            event_id (int): Evento do teste.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Listas do formulário, lidas
                pelo TaggingHandler.

        Returns:
            None.

        Raises:
            TaggingError: Se os dados forem inválidos, o teste não existir mais
                ou o banco falhar.
        """
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            record = self._validate(data, event_id, team, options, handler)
            found = handler.update_test(test_id, record)
        if not found:
            raise TaggingError("O teste não existe mais.")

    def delete(self, test_id: int) -> None:
        """Exclui o teste e suas tabelas anexas.

        Args:
            test_id (int): ID_TESTE_ETIQUETAGEM.

        Returns:
            None.

        Raises:
            TaggingError: Se o teste não existir mais ou o banco falhar.
        """
        with self._translate_db_error(), closing(TaggingHandler()) as handler:
            found = handler.delete_test(test_id)
        if not found:
            raise TaggingError("O teste não existe mais.")

    # --- Validação ---

    def _validate(
        self,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: TaggingHandler,
    ) -> TaggingRecord:
        """Confere todos os campos e monta o registro a gravar.

        Args:
            data (TaggingFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (TaggingHandler): Handler para conferir entidades.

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
        equipment_type = self._required(
            data.equipment_type,
            "Informe o tipo de equipamento.",
            MAX_DESCRIPTION_LENGTH,
        )
        test = TaggingTest(
            event_id=event_id,
            location=location,
            equipment_type=equipment_type,
            quantity=self._validate_quantity(data.quantity),
            type_approved=int(
                self._choice(
                    data.type_approved,
                    {"0", "1"},
                    "Informe se o equipamento é homologado.",
                )
            ),
            license=self._choice(
                data.license,
                self._values(options["licenses"], "CO_LICENCA"),
                "Escolha a licença.",
            ),
            permission=self._choice(
                data.permission,
                self._values(options["permissions"], "CO_PERMISSAO"),
                "Escolha a permissão da etiqueta.",
            ),
            notes=data.notes.strip() or None,
            created_at=self._parse_opened_at(data.opened_at),
        )
        labels = self._validate_labels(data.labels)
        if len(labels) != test.quantity:
            plural = "etiqueta" if test.quantity == 1 else "etiquetas"
            raise TaggingError(
                f"Informe {test.quantity} {plural}, uma por equipamento. "
                f"Foram informadas {len(labels)}."
            )
        return TaggingRecord(
            test=test,
            entity_id=entity_id,
            entity=entity,
            frequencies=self._validate_frequencies(data, options),
            labels=tuple(TaggingLabel(code) for code in labels),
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
    ) -> tuple[int | None, Entity | None]:
        """Confere a entidade escolhida na busca ou os dados da nova.

        Uma entidade nova não pode repetir o CPF/CNPJ de outra: nesse caso o
        usuário deve escolhê-la na busca, evitando cadastros duplicados.

        Args:
            data (TaggingFormData): Valores recebidos.
            options (Mapping[str, list[DbRow]]): Perfis válidos.
            handler (TaggingHandler): Handler para ler entidades.

        Returns:
            tuple[int | None, Entity | None]: ID da entidade escolhida, ou
                None e a entidade nova.

        Raises:
            TaggingError: Se a entidade não existir ou algum dado for inválido.
        """
        if data.entity_id.strip():
            try:
                entity_id = int(data.entity_id)
            except ValueError as error:
                raise TaggingError("A entidade escolhida é inválida.") from error
            if (
                not 0 < entity_id <= _MAX_INTEGER
                or handler.get_entity(entity_id) is None
            ):
                raise TaggingError(
                    "A entidade escolhida não existe mais. Busque-a novamente."
                )
            return entity_id, None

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
        if document:
            existing = handler.get_entity_by_document(document)
            if existing is not None:
                raise TaggingError(
                    f"O documento {document} já pertence à entidade "
                    f"{existing['NO_ENTIDADE']}. "
                    'Escolha-a em "Buscar entidade cadastrada".'
                )
        email = self._optional(data.entity_email, "O e-mail", MAX_EMAIL_LENGTH)
        if email and not _EMAIL.fullmatch(email):
            raise TaggingError("Informe um e-mail válido para a entidade.")
        return None, Entity(
            profile=profile,
            name=name,
            document=document,
            contact=self._optional(
                data.entity_contact, "O responsável", MAX_ENTITY_NAME_LENGTH
            ),
            phone=self._optional(data.entity_phone, "O telefone", MAX_PHONE_LENGTH),
            email=email,
        )

    def _validate_document(self, value: str, profile: str) -> str | None:
        """Confere o CPF (PF) ou o CNPJ (PJ); documento estrangeiro é livre.

        Args:
            value (str): Documento digitado, com ou sem pontuação.
            profile (str): Perfil da entidade.

        Returns:
            str | None: Só os dígitos para CPF/CNPJ, o texto para estrangeiro,
                ou None se vazio.

        Raises:
            TaggingError: Se o CPF/CNPJ for inválido ou o texto for longo demais.
        """
        size = _DOCUMENT_DIGITS.get(profile)
        if size is None:
            return self._optional(value, "O documento", MAX_DOCUMENT_LENGTH)
        digits = re.sub(r"\D", "", value)
        if not digits:
            return None
        kind = "CPF" if profile == "PF" else "CNPJ"
        if (
            len(digits) != size
            or len(set(digits)) == 1
            or not self._check_digits(digits)
        ):
            raise TaggingError(f"O {kind} informado é inválido. Confira os dígitos.")
        return digits

    @staticmethod
    def _check_digits(digits: str) -> bool:
        """Confere os dois dígitos verificadores de um CPF ou CNPJ.

        Args:
            digits (str): 11 (CPF) ou 14 (CNPJ) dígitos.

        Returns:
            bool: True se os dígitos verificadores conferem.
        """
        for position in (len(digits) - 2, len(digits) - 1):
            body = digits[:position]
            if len(digits) == 11:
                weights = range(position + 1, 1, -1)
            else:
                # CNPJ: pesos de 2 a 9 da direita para a esquerda, recomeçando em 2.
                weights = [(index % 8) + 2 for index in range(position)][::-1]
            total = sum(int(digit) * weight for digit, weight in zip(body, weights))
            check = 0 if total % 11 < 2 else 11 - total % 11
            if int(digits[position]) != check:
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
    def _validate_labels(values: list[str]) -> tuple[str, ...]:
        """Confere as etiquetas afixadas, sem repetição.

        Args:
            values (list[str]): Números recebidos.

        Returns:
            tuple[str, ...]: Etiquetas na ordem recebida, sem vazias nem repetidas.

        Raises:
            TaggingError: Se alguma etiqueta for longa demais.
        """
        labels: list[str] = []
        for value in values:
            label = value.strip()
            if len(label) > MAX_LABEL_LENGTH:
                raise TaggingError(
                    f"A etiqueta {label[:MAX_LABEL_LENGTH]}… passa de "
                    f"{MAX_LABEL_LENGTH} caracteres."
                )
            if label and label not in labels:
                labels.append(label)
        return tuple(labels)

    def _validate_frequencies(
        self, data: TaggingFormData, options: Mapping[str, list[DbRow]]
    ) -> tuple[TaggingFrequency, ...]:
        """Confere as emissões de RF, montadas a partir das três listas.

        Args:
            data (TaggingFormData): Valores recebidos.
            options (Mapping[str, list[DbRow]]): Larguras e tipos de aplicação.

        Returns:
            tuple[TaggingFrequency, ...]: Emissões sem repetição de frequência e
                largura.

        Raises:
            TaggingError: Se as listas não andarem juntas ou um valor for inválido.
        """
        rows = (data.frequencies, data.bandwidth_ids, data.application_type_ids)
        if len({len(values) for values in rows}) != 1:
            raise TaggingError(
                "As emissões de RF chegaram incompletas. Adicione-as novamente."
            )
        bandwidths = self._values(options["bandwidths"], "ID_BW")
        application_types = self._values(
            options["application_types"], "ID_TIPO_APLICACAO"
        )
        frequencies: list[TaggingFrequency] = []
        for frequency, bandwidth_id, application_type_id in zip(*rows):
            emission = TaggingFrequency(
                frequency=self._parse_frequency(frequency),
                bandwidth_id=int(
                    self._choice(
                        bandwidth_id,
                        bandwidths,
                        "Escolha a largura de banda de cada emissão.",
                    )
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
                (item.frequency, item.bandwidth_id)
                == (emission.frequency, emission.bandwidth_id)
                for item in frequencies
            ):
                raise TaggingError(
                    f"A emissão de {emission.frequency} MHz foi informada duas vezes."
                )
            frequencies.append(emission)
        return tuple(frequencies)

    @staticmethod
    def _parse_frequency(value: str) -> Decimal:
        """Converte uma frequência positiva em MHz com até 3 casas decimais.

        Args:
            value (str): Valor recebido, com ponto ou vírgula decimal.

        Returns:
            Decimal: Valor dentro do limite de NUMERIC(12, 3).

        Raises:
            TaggingError: Se o valor for inválido.
        """
        message = "Informe a frequência maior que zero, com até 3 casas decimais."
        try:
            number = Decimal(value.strip().replace(",", "."))
        except InvalidOperation as error:
            raise TaggingError(message) from error
        if (
            not number.is_finite()
            or not 0 < number <= _MAX_NUMERIC
            or number != number.quantize(Decimal("0.001"))
        ):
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
        except ForeignKeyViolation as error:
            raise TaggingError(
                "Um dos valores escolhidos não existe mais. "
                "Recarregue a página e tente novamente."
            ) from error
        except Error as error:
            raise TaggingError(
                "Não foi possível gravar o teste no banco de dados.", unavailable=True
            ) from error
