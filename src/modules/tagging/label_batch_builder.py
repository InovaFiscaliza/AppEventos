"""Monta os lotes informados nos cadastros de evento e de grupo."""

from collections.abc import Mapping
from dataclasses import replace

from src.modules.arts.label_identity import LabelIdentity
from src.modules.arts.models import ArtError
from src.modules.tagging.label_ranges import LabelRanges
from src.modules.tagging.models import (
    BATCH_SCOPES,
    GroupLabelFieldsData,
    LabelBatch,
    LabelFieldsData,
    TaggingError,
)


class LabelBatchBuilder:
    """Junta as faixas e a aparência das etiquetas nos lotes a gravar.

    Args:
        None.

    Returns:
        LabelBatchBuilder: Montagem dos lotes, sem estado próprio.
    """

    @staticmethod
    def build(
        data: LabelFieldsData,
        images: Mapping[str, bytes],
        group_id: int | None,
        scope: str,
        *,
        has_forbidden: bool = True,
    ) -> list[LabelBatch]:
        """Valida os campos de etiquetas e monta um lote por faixa.

        As faixas são opcionais e podem ser completadas na página do evento.

        Args:
            data (LabelFieldsData): Valores recebidos do formulário.
            images (Mapping[str, bytes]): Arquivos enviados, pelas chaves
                `label_image`, `local_image` e `forbidden_image`.
            group_id (int | None): Grupo do evento, se houver.
            scope (str): Onde valem as etiquetas permitidas; chave de BATCH_SCOPES.
            has_forbidden (bool): Se as de uso não permitido são aceitas.

        Com GroupLabelFieldsData, monta também os lotes locais, que aguardam o
        evento da sede do prefixo.

        Returns:
            list[LabelBatch]: Lotes ainda sem o evento ou o grupo novo. Os de uma
                mesma aparência têm o mesmo objeto em `art`.

        Raises:
            TaggingError: Se uma faixa ou a aparência for inválida.
        """
        blocks = [
            (
                LabelBatch(group_id, None, BATCH_SCOPES[scope], 0, 0),
                LabelRanges.parse(
                    data.label_acronyms,
                    data.label_initial_numbers,
                    data.label_final_numbers,
                ),
                data.label_identity,
                images.get("label_image", b""),
            )
        ]
        if has_forbidden:
            blocks.append(
                (
                    LabelBatch(group_id, None, BATCH_SCOPES["forbidden"], 0, 0),
                    LabelRanges.parse(
                        data.forbidden_acronyms,
                        data.forbidden_initial_numbers,
                        data.forbidden_final_numbers,
                    ),
                    data.forbidden_identity,
                    images.get("forbidden_image", b""),
                )
            )
        shared = [item for _, ranges, *_ in blocks for item in ranges]
        LabelRanges.check_disjoint(shared)
        if isinstance(data, GroupLabelFieldsData):
            local = LabelRanges.parse(
                data.local_acronyms,
                data.local_initial_numbers,
                data.local_final_numbers,
            )
            if any(item.code is None for item in local):
                raise TaggingError("Informe o prefixo da sede em cada faixa local.")
            # Sedes diferentes podem repetir números; as faixas gerais, não.
            for item in local:
                LabelRanges.check_disjoint([*shared, item])
            blocks.append(
                (
                    LabelBatch(group_id, None, BATCH_SCOPES["waiting"], 0, 0),
                    local,
                    data.local_identity,
                    images.get("local_image", b""),
                )
            )
        batches = []
        for model, ranges, identity, image in blocks:
            try:
                art = LabelIdentity.parse(identity).build_art(image)
            except ArtError as error:
                raise TaggingError(str(error)) from error
            if art is not None and not ranges:
                raise TaggingError(
                    "Adicione ao menos uma faixa para usar a etiqueta escolhida."
                )
            batches += [
                replace(
                    model,
                    initial_number=item.first,
                    final_number=item.last,
                    acronym=item.code,
                    art=art,
                )
                for item in ranges
            ]
        return batches
