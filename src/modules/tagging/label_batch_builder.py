"""Monta os lotes a partir das faixas informadas nos formulários."""

from collections.abc import Collection, Mapping
from dataclasses import replace

from src.modules.arts.label_identity import LabelIdentity
from src.modules.arts.models import ArtError, LabelArt
from src.modules.tagging.label_ranges import LabelRanges
from src.modules.tagging.models import (
    BATCH_SCOPES,
    LabelBatch,
    LabelFieldsData,
    LabelRangesData,
    TaggingError,
)

# Lote de sede do grupo cujo evento ainda não foi cadastrado.
_WAITING = "waiting"
# Aparência de cada escopo: os campos <prefixo>_identity e <prefixo>_image.
_ART_PREFIXES = {
    "event": "label",
    "all": "label",
    _WAITING: "local",
    "forbidden": "forbidden",
}


class LabelBatchBuilder:
    """Valida as faixas de um formulário e monta um lote para cada uma.

    Args:
        None.

    Returns:
        LabelBatchBuilder: Montagem dos lotes, sem estado próprio.
    """

    @staticmethod
    def build(
        data: LabelRangesData,
        group_id: int | None,
        scopes: Collection[str],
    ) -> list[LabelBatch]:
        """Valida as faixas e monta os lotes, na ordem do formulário.

        A sobreposição com os lotes já gravados é conferida na gravação.

        Args:
            data (LabelRangesData): Valores recebidos do formulário.
            group_id (int | None): Grupo dono da numeração, se houver.
            scopes (Collection[str]): Chaves de BATCH_SCOPES aceitas no formulário.

        Returns:
            list[LabelBatch]: Um lote por faixa, ainda sem evento. Vazia sem faixas.

        Raises:
            TaggingError: Se uma faixa ou o lugar em que ela vale for inválido,
                ou se duas repetirem números onde se confundiriam.
        """
        ranges = LabelRanges.parse(
            data.label_acronyms, data.label_initial_numbers, data.label_final_numbers
        )
        if len(data.label_scopes) != len(ranges) or not set(data.label_scopes) <= set(
            scopes
        ):
            raise TaggingError("Informe onde cada faixa de etiquetas vale.")
        items = list(zip(data.label_scopes, ranges, strict=True))
        seats = [item for scope, item in items if scope == _WAITING]
        if any(item.code is None for item in seats):
            raise TaggingError(
                "Informe o prefixo da sede em cada faixa permitida em um local."
            )
        # Sedes diferentes podem repetir números; as outras faixas, não.
        shared = [item for scope, item in items if scope != _WAITING]
        LabelRanges.check_disjoint(shared)
        for item in seats:
            LabelRanges.check_disjoint([*shared, item])
        return [
            LabelBatch(
                event_group_id=group_id,
                event_id=None,
                permission_code=BATCH_SCOPES[scope],
                initial_number=item.first,
                final_number=item.last,
                acronym=item.code,
            )
            for scope, item in items
        ]

    @staticmethod
    def build_with_art(
        data: LabelFieldsData,
        images: Mapping[str, bytes],
        group_id: int | None,
        scopes: Collection[str],
    ) -> list[LabelBatch]:
        """Monta os lotes de um evento ou de um grupo novo, com a aparência escolhida.

        Args:
            data (LabelFieldsData): Valores recebidos do formulário.
            images (Mapping[str, bytes]): Arquivos enviados, pelas chaves
                `label_image`, `local_image` e `forbidden_image`.
            group_id (int | None): Grupo do evento, se houver.
            scopes (Collection[str]): Chaves de BATCH_SCOPES aceitas no formulário.

        Returns:
            list[LabelBatch]: Lotes ainda sem o evento e sem o grupo novo. Os de uma
                mesma aparência têm o mesmo objeto em `art`.

        Raises:
            TaggingError: Se uma faixa ou a aparência for inválida.
        """
        batches = LabelBatchBuilder.build(data, group_id, scopes)
        prefixes = [_ART_PREFIXES[scope] for scope in data.label_scopes]
        arts: dict[str, LabelArt | None] = {}
        for prefix in dict.fromkeys(_ART_PREFIXES[scope] for scope in scopes):
            try:
                identity = LabelIdentity.parse(getattr(data, f"{prefix}_identity"))
                arts[prefix] = identity.build_art(images.get(f"{prefix}_image", b""))
            except ArtError as error:
                raise TaggingError(str(error)) from error
            if arts[prefix] is not None and prefix not in prefixes:
                raise TaggingError(
                    "Adicione ao menos uma faixa para usar a etiqueta escolhida."
                )
        return [
            replace(batch, art=arts[prefix])
            for batch, prefix in zip(batches, prefixes, strict=True)
        ]
