"""Monta os lotes informados nos cadastros de evento e de grupo."""

from collections.abc import Mapping
from dataclasses import replace

from src.modules.tagging.label_identity import LabelIdentity
from src.modules.tagging.label_ranges import LabelRanges
from src.modules.tagging.models import (
    BATCH_SCOPES,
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
                `label_image` e `forbidden_image`.
            group_id (int | None): Grupo do evento, se houver.
            scope (str): Onde valem as etiquetas permitidas; chave de BATCH_SCOPES.
            has_forbidden (bool): Se as de uso não permitido são aceitas.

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
                    data.label_codes, data.label_firsts, data.label_lasts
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
                        data.forbidden_codes,
                        data.forbidden_firsts,
                        data.forbidden_lasts,
                    ),
                    data.forbidden_identity,
                    images.get("forbidden_image", b""),
                )
            )
        LabelRanges.check_disjoint(item for _, ranges, *_ in blocks for item in ranges)
        batches = []
        for model, ranges, identity, image in blocks:
            art = LabelIdentity.parse(identity).build_art(image)
            if art is not None and not ranges:
                raise TaggingError(
                    "Adicione ao menos uma faixa para usar a etiqueta escolhida."
                )
            batches += [
                replace(
                    model, first=item.first, last=item.last, code=item.code, art=art
                )
                for item in ranges
            ]
        return batches
