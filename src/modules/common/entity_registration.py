"""Valida a entidade e os responsáveis informados num formulário de cadastro."""

import re

from src.infra.db_handler import DbRow
from src.modules.common.entity_handler import EntityHandler
from src.modules.common.models import (
    MAX_DOCUMENT_LENGTH,
    MAX_EMAIL_LENGTH,
    MAX_ENTITY_NAME_LENGTH,
    MAX_INTEGER,
    MAX_PHONE_LENGTH,
    Entity,
    EntityFormData,
    RegistrationError,
    Responsible,
)
from src.modules.common.registration import Registration
from src.modules.common.responsible_handler import ResponsibleHandler

# TEMPORÁRIO: desligado a pedido do usuário em 18/12/2026, enquanto o sistema é
# testado com dados fictícios. Com False, CPF e CNPJ não têm formato nem dígitos
# verificadores conferidos. Religue (True) antes de usar dados reais.
VALIDATE_DOCUMENT_DIGITS = False

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
# Perfis cujo documento tem formato e dígitos verificadores conhecidos. O CNPJ
# pode ter letras nas 12 primeiras posições (CNPJ alfanumérico, desde julho de
# 2026); os 2 verificadores são sempre dígitos.
_DOCUMENT_FORMATS = {
    "PF": ("CPF", re.compile(r"[0-9]{11}")),
    "PJ": ("CNPJ", re.compile(r"[0-9A-Z]{12}[0-9]{2}")),
}
# Pontuação aceita na digitação do CPF/CNPJ e removida antes de gravar.
_DOCUMENT_PUNCTUATION = re.compile(r"[.\-/\s]")
# Perfil de entidade em que a própria pessoa é a responsável (CO_PERFIL).
PERSON_PROFILE = "PF"


class EntityRegistration(Registration):
    """Aplica as regras da entidade e dos responsáveis de um registro.

    Serve a qualquer cadastro que grave entidade (teste e etiquetagem, emissão
    suspeita, incidente): levanta o erro do módulo que a criou.

    Args:
        error (type[RegistrationError]): Exceção do módulo, como TaggingError.

    Returns:
        EntityRegistration: Regras da entidade, sem estado além do tipo de erro.
    """

    def __init__(self, error: type[RegistrationError] = RegistrationError) -> None:
        self.error = error

    # --- Validação ---

    def validate(
        self,
        data: EntityFormData,
        event_id: int,
        profiles: list[DbRow],
        handler: ResponsibleHandler,
    ) -> tuple[Entity, tuple[Responsible, ...]]:
        """Confere a entidade e monta os responsáveis dela no evento.

        Na pessoa física, a própria pessoa é a responsável; nos demais
        perfis valem as listas `responsible_*`.

        Args:
            data (EntityFormData): Valores recebidos.
            event_id (int): Evento do registro.
            profiles (list[DbRow]): Perfis válidos (EntityHandler.list_profiles).
            handler (ResponsibleHandler): Handler para ler entidades e pessoas.

        Returns:
            tuple[Entity, tuple[Responsible, ...]]: A entidade (com `id` se
                já cadastrada) e os responsáveis a gravar e vincular.

        Raises:
            RegistrationError: Na primeira regra violada, com o tipo de `error`.
        """
        entity = self._validate_entity(data, profiles, handler)
        if entity.profile_code == PERSON_PROFILE:
            return entity, self._validate_own_responsible(data, entity)
        return entity, self._validate_responsibles(data, event_id, entity.id, handler)

    def validate_optional(
        self,
        data: EntityFormData,
        event_id: int,
        profiles: list[DbRow],
        handler: ResponsibleHandler,
    ) -> tuple[Entity | None, tuple[Responsible, ...]]:
        """Confere a entidade, se houver, como em validate.

        Para registros em que o dono pode não ser identificado, como uma
        emissão clandestina. A entidade conta como informada quando vem
        escolhida da busca ou com nome ou documento digitados; o perfil
        sozinho não conta. Responsáveis sem entidade são recusados: o
        responsável é vínculo da entidade no evento e se perderia.

        Args:
            data (EntityFormData): Valores recebidos.
            event_id (int): Evento do registro.
            profiles (list[DbRow]): Perfis válidos (EntityHandler.list_profiles).
            handler (ResponsibleHandler): Handler para ler entidades e pessoas.

        Returns:
            tuple[Entity | None, tuple[Responsible, ...]]: A entidade e os
                responsáveis, como em validate, ou (None, ()) sem entidade.

        Raises:
            RegistrationError: Na primeira regra violada, com o tipo de `error`.
        """
        informed = (data.entity_id, data.entity_name, data.entity_document_code)
        if any(value.strip() for value in informed):
            return self.validate(data, event_id, profiles, handler)
        if any(name.strip() for name in data.responsible_names):
            raise self.error(
                "Informe a entidade dos responsáveis, ou retire-os da lista."
            )
        return None, ()

    def validate_alone(
        self, data: EntityFormData, profiles: list[DbRow], handler: EntityHandler
    ) -> Entity:
        """Confere a entidade de um registro sem responsáveis, como a UTE.

        Vale o mesmo que em validate: a escolhida na busca é reaproveitada, e a
        nova não pode repetir o documento de outra. Aqui o CPF ou o CNPJ é
        obrigatório, porque é só por ele que a entidade será reconhecida depois.

        Args:
            data (EntityFormData): Valores recebidos; os responsáveis são ignorados.
            profiles (list[DbRow]): Perfis válidos (EntityHandler.list_profiles).
            handler (EntityHandler): Handler para ler entidades.

        Returns:
            Entity: A cadastrada, com `id`, ou a nova, sem `id`.

        Raises:
            RegistrationError: Na primeira regra violada, com o tipo de `error`.
        """
        entity = self._validate_entity(data, profiles, handler)
        needs_document = entity.id is None and entity.profile_code in _DOCUMENT_FORMATS
        if needs_document and not entity.document_code:
            kind, _ = _DOCUMENT_FORMATS[entity.profile_code]
            raise self.error(f"Informe o {kind} da entidade.")
        return entity

    def find_registered(
        self, data: EntityFormData, handler: EntityHandler
    ) -> DbRow | None:
        """Procura a entidade já cadastrada com o perfil e o documento recebidos.

        Args:
            data (EntityFormData): Perfil e documento, talvez incompletos.
            handler (EntityHandler): Handler para procurar a entidade.

        Returns:
            DbRow | None: Linha de TB_ENTIDADE; None se não houver ou se o
                documento não identificar ninguém (vazio, inválido ou estrangeiro).

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        profile = data.entity_profile_code
        if profile not in _DOCUMENT_FORMATS:
            return None
        try:
            document = self._validate_document(data.entity_document_code, profile)
        except self.error:
            return None
        return handler.get_entity_by_document(profile, document) if document else None

    def _validate_entity(
        self,
        data: EntityFormData,
        profiles: list[DbRow],
        handler: EntityHandler,
    ) -> Entity:
        """Confere a entidade escolhida na busca ou os dados da nova.

        Uma entidade nova não pode repetir o CPF/CNPJ de outra do mesmo perfil:
        nesse caso o usuário deve escolhê-la na busca, evitando cadastros
        duplicados. Documento estrangeiro não tem formato garantido e não é
        comparado. Os contatos ficam nos responsáveis, não na entidade.

        Args:
            data (EntityFormData): Valores recebidos.
            profiles (list[DbRow]): Perfis válidos (EntityHandler.list_profiles).
            handler (EntityHandler): Handler para ler entidades.

        Returns:
            Entity: A escolhida, com `id` e os dados do banco, ou a nova, sem `id`.

        Raises:
            RegistrationError: Se a entidade não existir ou algum dado for inválido.
        """
        if data.entity_id.strip():
            try:
                entity_id = int(data.entity_id)
            except ValueError as error:
                raise self.error("A entidade escolhida é inválida.") from error
            row = None
            if 0 < entity_id <= MAX_INTEGER:
                row = handler.get_entity(entity_id)
            if row is None:
                raise self.error(
                    "A entidade escolhida não existe mais. Busque-a novamente."
                )
            return Entity.from_row(row)

        profile = self._choice(
            data.entity_profile_code,
            self._values(profiles, "CO_PERFIL"),
            "Escolha o perfil da entidade.",
        )
        name = self._required(
            data.entity_name,
            "Informe o nome ou a razão social da entidade.",
            MAX_ENTITY_NAME_LENGTH,
        )
        document = self._validate_document(data.entity_document_code, profile)
        if document and profile in _DOCUMENT_FORMATS:
            existing = handler.get_entity_by_document(profile, document)
            if existing is not None:
                raise self.error(
                    f"O documento {document} já pertence à entidade "
                    f"{existing['NO_ENTIDADE']}. "
                    'Escolha-a em "Buscar entidade cadastrada".'
                )
        return Entity(profile_code=profile, name=name, document_code=document)

    def _validate_own_responsible(
        self, data: EntityFormData, entity: Entity
    ) -> tuple[Responsible, ...]:
        """Monta o responsável da entidade pessoa física: ela mesma.

        Nome e CPF vêm da entidade; o contato, de `own_phone_code` e `own_email`.
        As listas `responsible_*` são ignoradas. Se a pessoa já estiver
        cadastrada (o CPF a identifica), o contato informado atualiza o dela.

        Args:
            data (EntityFormData): Valores recebidos.
            entity (Entity): Dados da entidade, nova ou escolhida.

        Returns:
            tuple[Responsible, ...]: A própria pessoa.

        Raises:
            RegistrationError: Se faltar o CPF ou o contato for inválido.
        """
        if not entity.document_code:
            raise self.error(
                f"Informe o CPF de {entity.name}: na pessoa física, "
                "ela mesma é a responsável."
            )
        phone, email = self._validate_contact(
            data.own_phone_code, data.own_email, entity.name
        )
        return (
            Responsible(
                name=entity.name,
                document_code=entity.document_code,
                phone_code=phone,
                email=email,
            ),
        )

    def _validate_responsibles(
        self,
        data: EntityFormData,
        event_id: int,
        entity_id: int | None,
        handler: ResponsibleHandler,
    ) -> tuple[Responsible, ...]:
        """Confere a lista de responsáveis: pessoas já cadastradas e novas.

        A entidade precisa de ao menos um responsável no evento: um da lista
        ou um já vinculado (entidade cadastrada). A mesma pessoa não pode
        aparecer duas vezes, nem pelo ID nem pelo documento.

        Args:
            data (EntityFormData): Valores recebidos.
            event_id (int): Evento do teste.
            entity_id (int | None): Entidade escolhida, ou None se for nova.
            handler (ResponsibleHandler): Handler para ler responsáveis.

        Returns:
            tuple[Responsible, ...]: Responsáveis validados, com `id` os já
                cadastrados.

        Raises:
            RegistrationError: Se faltar responsável ou algum dado for inválido.
        """
        rows = (
            data.responsible_ids,
            data.responsible_names,
            data.responsible_document_codes,
            data.responsible_is_foreign,
            data.responsible_phone_codes,
            data.responsible_emails,
        )
        if len({len(values) for values in rows}) != 1:
            raise self.error(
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
                raise self.error(f"{person.name} foi informado duas vezes.")
            if person.document_code and any(
                (item.document_code, item.is_foreign)
                == (person.document_code, person.is_foreign)
                for item in people
            ):
                raise self.error(
                    f"O documento {person.document_code} foi informado em dois "
                    "responsáveis."
                )
            people.append(person)

        if not people and (
            entity_id is None or not handler.list_responsibles(event_id, entity_id)
        ):
            raise self.error("Informe ao menos um responsável pela entidade.")
        return tuple(people)

    def _validate_known_responsible(
        self,
        person_id: str,
        name: str,
        phone: str,
        email: str,
        handler: ResponsibleHandler,
    ) -> Responsible:
        """Confere uma pessoa já cadastrada, com nome e contato corrigidos.

        O documento não muda: é o que identifica a pessoa, e vem do banco.

        Args:
            person_id (str): ID_RESPONSAVEL recebido.
            name (str): Nome, talvez corrigido.
            phone (str): Telefone, talvez corrigido.
            email (str): E-mail, talvez corrigido.
            handler (ResponsibleHandler): Handler para ler a pessoa.

        Returns:
            Responsible: Pessoa com `id`, documento do banco e dados recebidos.

        Raises:
            RegistrationError: Se a pessoa não existir ou algum dado for inválido.
        """
        try:
            number = int(person_id)
        except ValueError as error:
            raise self.error("Um dos responsáveis escolhidos é inválido.") from error
        row = None
        if 0 < number <= MAX_INTEGER:
            row = handler.get_responsible(number)
        if row is None:
            raise self.error(
                "Um dos responsáveis escolhidos não existe mais. Recarregue a página."
            )
        text = self._required(
            name, "Informe o nome do responsável.", MAX_ENTITY_NAME_LENGTH
        )
        phone_text, address = self._validate_contact(phone, email, text)
        return Responsible(
            name=text,
            document_code=row["CO_DOCUMENTO"],
            is_foreign=bool(row["IC_ESTRANGEIRO"]),
            phone_code=phone_text,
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
            RegistrationError: Se algum dado for inválido.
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
                raise self.error(f"Informe o CPF de {text}.")
        phone_text, address = self._validate_contact(phone, email, text)
        return Responsible(
            name=text,
            document_code=code,
            is_foreign=is_foreign == "1",
            phone_code=phone_text,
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
            RegistrationError: Se o e-mail for inválido ou algum valor longo demais.
        """
        address = self._optional(email, "O e-mail", MAX_EMAIL_LENGTH)
        if address and not _EMAIL.fullmatch(address):
            raise self.error(f"Informe um e-mail válido para {name}.")
        return self._optional(phone, "O telefone", MAX_PHONE_LENGTH), address

    def _validate_document(self, value: str, profile: str) -> str | None:
        """Confere o CPF (PF) ou o CNPJ (PJ); documento estrangeiro é livre.

        Com VALIDATE_DOCUMENT_DIGITS desligado, o CPF/CNPJ só perde a
        pontuação e respeita o tamanho da coluna.

        Args:
            value (str): Documento digitado, com ou sem pontuação.
            profile (str): Perfil da entidade; "PF" também confere o CPF de
                um responsável.

        Returns:
            str | None: CPF/CNPJ sem pontuação e em maiúsculas, o texto para
                estrangeiro, ou None se vazio.

        Raises:
            RegistrationError: Se o CPF/CNPJ for inválido ou o texto for longo demais.
        """
        if profile not in _DOCUMENT_FORMATS:
            return self._optional(value, "O documento", MAX_DOCUMENT_LENGTH)
        kind, pattern = _DOCUMENT_FORMATS[profile]
        code = _DOCUMENT_PUNCTUATION.sub("", value).upper()
        if not code:
            return None
        if not VALIDATE_DOCUMENT_DIGITS:
            return self._optional(code, f"O {kind}", MAX_DOCUMENT_LENGTH)
        if (
            not pattern.fullmatch(code)
            or len(set(code)) == 1
            or not self._check_digits(code)
        ):
            raise self.error(f"O {kind} informado é inválido. Confira os dígitos.")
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
