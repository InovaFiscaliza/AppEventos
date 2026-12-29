"""Valida, registra, atualiza e exclui testes de etiquetagem."""

import re
from collections.abc import Collection, Mapping
from typing import cast

from src.infra.db_handler import DbRow
from src.modules.common.entity_registration import EntityRegistration
from src.modules.common.models import MAX_INTEGER, MAX_LOCATION_LENGTH
from src.modules.common.record_registration import RecordRegistration
from src.modules.tagging.models import (
    MAX_APPROVAL_NUMBER_LENGTH,
    MAX_LABEL_LENGTH,
    MAX_OTHER_EQUIPMENT_LENGTH,
    OTHER_EQUIPMENT_TYPE,
    UTE_LICENSE,
    TaggingError,
    TaggingFiscal,
    TaggingFormData,
    TaggingLabel,
    TaggingTest,
)
from src.modules.tagging.tagging_attachments import TaggingAttachments
from src.modules.tagging.tagging_handler import TaggingHandler

_LABEL = re.compile(r"[0-9]+")


class TaggingRegistration(RecordRegistration):
    """Aplica as regras do teste e etiquetagem e grava pelo TaggingHandler.

    A autorização (equipe do evento, coordenador ou admin) é conferida pela
    rota antes de chamar esta classe. A entidade e os responsáveis seguem as
    regras comuns de EntityRegistration.

    Attributes:
        Os mesmos de RecordRegistration.
    """

    error = TaggingError
    handler = TaggingHandler
    attachments = TaggingAttachments
    missing_message = "O teste não existe mais."
    conflict_message = (
        "Uma etiqueta ou um documento acabou de ser gravado em outro cadastro. "
        "Confira os dados e tente novamente."
    )
    failure_message = "Não foi possível gravar o teste no banco de dados."

    def _validate(
        self,
        data: TaggingFormData,
        event_id: int,
        team: Collection[int],
        options: Mapping[str, list[DbRow]],
        handler: TaggingHandler,
        record_id: int | None,
    ) -> TaggingTest:
        """Confere os campos na ordem da tela e monta o registro.

        Args:
            data (TaggingFormData): Valores recebidos.
            event_id (int): Evento de trabalho.
            team (Collection[int]): IDs da equipe do evento.
            options (Mapping[str, list[DbRow]]): Valores válidos das listas.
            handler (TaggingHandler): Handler com a conexão em uso.
            record_id (int | None): Registro em edição, ou None na inclusão.

        Returns:
            TaggingTest: Registro validado, com os filhos.

        Raises:
            TaggingError: Na primeira regra violada.
        """
        location = self._required(
            data.location, "Informe o local do teste.", MAX_LOCATION_LENGTH
        )
        fiscal_ids = self._validate_fiscais(data.fiscal_ids, team)
        entity, responsibles = EntityRegistration(TaggingError).validate(
            data, event_id, options["profiles"], handler
        )
        approved = self._choice(
            data.is_equipment_approved,
            {"0", "1"},
            "Informe se o equipamento é homologado.",
        )
        approval_number = None
        if approved == "1":
            approval_number = self._required(
                data.approval_number,
                "Informe o número de homologação do equipamento.",
                MAX_APPROVAL_NUMBER_LENGTH,
            )
        equipment_type = self._choice(
            data.equipment_type_code,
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
        quantity = self._validate_quantity(data.equipment_quantity)
        license_code = self._choice(
            data.license_code,
            self._values(options["licenses"], "CO_LICENCA"),
            "Escolha a licença.",
        )
        # Com outra licença, a UTE escolhida antes de trocá-la é descartada.
        ute_id = (
            self._validate_ute(data.ute_id, options["utes"])
            if license_code == UTE_LICENSE
            else None
        )
        permission = self._choice(
            data.permission_code,
            self._values(options["permissions"], "CO_PERMISSAO"),
            "Escolha a permissão das etiquetas.",
        )
        codes = self._parse_labels(data.label_codes)
        if len(codes) != quantity:
            plural = "etiqueta" if quantity == 1 else "etiquetas"
            raise TaggingError(
                f"Informe {quantity} {plural}, uma por equipamento. "
                f"Foram informadas {len(codes)}."
            )
        labels = self._validate_labels(
            codes, event_id, permission, options, handler, record_id
        )
        return TaggingTest(
            event_id=event_id,
            entity=entity,
            location=location,
            equipment_type_code=equipment_type,
            equipment_quantity=quantity,
            is_equipment_approved=approved == "1",
            license_code=license_code,
            ute_id=ute_id,
            permission_code=permission,
            notes=data.notes.strip() or None,
            approval_number=approval_number,
            equipment_type_other=equipment_type_other,
            created_at=self._parse_opened_at(data.opened_at),
            id=record_id,
            responsibles=responsibles,
            frequencies=self._validate_frequencies(data, options),
            labels=labels,
            fiscais=tuple(TaggingFiscal(fiscal) for fiscal in fiscal_ids),
        )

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
        if not 0 < quantity <= MAX_INTEGER:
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
