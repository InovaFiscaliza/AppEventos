"""Telas comuns ao teste, à emissão suspeita e ao incidente: cadastro e consulta."""

import logging
from abc import abstractmethod
from collections.abc import Sequence
from contextlib import closing
from datetime import datetime
from typing import ClassVar

from fastapi import HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from psycopg import Error

from src.infra.db_handler import DbRow
from src.modules.common.models import (
    AttachmentUpload,
    PlacedRecordFormData,
    RecordFormData,
)
from src.modules.common.record_handler import RecordHandler, TicketedRecordHandler
from src.modules.common.record_registration import RecordRegistration
from src.modules.events.event_handler import EventHandler
from src.web.common.attachment_responses import attachment_response, thumbnail_response
from src.web.common.notices import notify
from src.web.common.record_form import (
    TIMEZONE,
    as_number,
    attachment_items,
    attachment_rules,
    chosen_entity_id,
    chosen_fiscal_ids,
    chosen_municipality_code,
    entity_json,
    municipality_options,
    responsible_json,
)
from src.web.layout.rendering import render_page
from src.web.layout.work_event import (
    query_event_context,
    work_event_context,
    work_event_data,
)

logger = logging.getLogger(__name__)


class RecordPages:
    """Monta as telas de um tipo de registro do evento de trabalho.

    As rotas de cada módulo só declaram o endereço e os campos e chamam os
    métodos daqui. Os templates recebem o objeto em `page` e leem dele os nomes
    de rota e os textos.

    Attributes:
        registration (type[RecordRegistration]): Regras de gravação do módulo.
        form_data (type[RecordFormData]): Campos do formulário.
        slug (str): Tipo do registro nos menus, igual ao fim do endereço.
        routes (dict[str, str]): Nomes das rotas: `form`, `save`, `query`,
            `detail`, `save_changes` e `attachment`. A da miniatura é a do
            anexo com o final `_thumbnail`.
        id_name (str): Parâmetro do identificador nas rotas, como `test_id`.
        prefix (str): Início dos ids do formulário, como em `formulario-teste`.
        new_page (str): Template do cadastro (estende common/record_new.html).
        list_page (str): Template da lista (estende common/record_list.html).
        detail_page (str): Template do detalhe (estende common/record_detail.html).
        title (str): Título da lista.
        singular (str): Nome do registro nas mensagens.
        plural (str): Nome dos registros nas mensagens.
        gender (str): "a" ou "o", para concordar com o nome.
        created_text (str): Aviso exibido depois do cadastro.
    """

    registration: ClassVar[type[RecordRegistration]]
    form_data: ClassVar[type[RecordFormData]]
    slug: ClassVar[str]
    routes: ClassVar[dict[str, str]]
    id_name: ClassVar[str]
    prefix: ClassVar[str]
    new_page: ClassVar[str]
    list_page: ClassVar[str]
    detail_page: ClassVar[str]
    title: ClassVar[str]
    singular: ClassVar[str]
    plural: ClassVar[str]
    gender: ClassVar[str]
    created_text: ClassVar[str]

    @property
    def the_record(self) -> str:
        """Nome do registro com o artigo, como "a emissão".

        Args:
            None.

        Returns:
            str: Texto para as mensagens.
        """
        return f"{self.gender} {self.singular}"

    # --- Cadastro ---

    def show_form(self, request: Request, entity_id: int | None = None) -> HTMLResponse:
        """Apresentação: formulário de um registro novo.

        Args:
            request (Request): Requisição atual.
            entity_id (int | None): Entidade já escolhida.

        Returns:
            HTMLResponse: Página de cadastro no evento de trabalho.
        """
        data = self.form_data(entity_id=str(entity_id or ""))
        context = self._registration_context(request)
        form = None
        if context["work_event"]:
            form = self.load_form(context["work_event"]["ID_EVENTO"], data)
        return self._render_form(request, data, context, form)

    def save(
        self, request: Request, data: RecordFormData, uploads: list[AttachmentUpload]
    ) -> HTMLResponse | RedirectResponse:
        """Transação: grava um registro novo e volta ao formulário.

        Args:
            request (Request): Requisição atual.
            data (RecordFormData): Campos enviados.
            uploads (list[AttachmentUpload]): Arquivos enviados.

        Returns:
            HTMLResponse | RedirectResponse: Formulário vazio, com o aviso, ou o
                mesmo com o erro: 403 sem evento de trabalho, 400 com dados
                inválidos e 503 se o banco falhar.
        """
        fiscal_id = request.session.get("fiscal_id")
        context = self._registration_context(request)
        if fiscal_id is None or not context["work_event"]:
            context["error"] = "Escolha o evento de trabalho para registrar."
            return self._render_form(request, data, context, None, status_code=403)
        event_id = context["work_event"]["ID_EVENTO"]
        form = self.load_form(event_id, data)
        if form is None:
            return self._render_form(request, data, context, form, status_code=503)
        registration = self.registration()
        try:
            _, entity_id = registration.register(
                data,
                event_id,
                _team_ids(form),
                form["options"],
                uploads,
                author_id=fiscal_id,
            )
        except registration.error as error:
            context.update(error=str(error), lost_uploads=len(uploads))
            status = 503 if error.unavailable else 400
            return self._render_form(request, data, context, form, status_code=status)
        self._notify(request, "cadastrad", self.created_text)
        return RedirectResponse(self._next_form_url(entity_id), status_code=303)

    def _registration_context(self, request: Request) -> dict:
        """Acesso: evento de trabalho e menus da tela de cadastro.

        Args:
            request (Request): Requisição atual.

        Returns:
            dict: `page`, evento de trabalho, eventos que o usuário registra e aviso.
        """
        events = work_event_data(request)
        return {
            "page": self,
            "registration_type": self.slug,
            "needs_work_event": True,
            "return_route": self.routes["form"],
            "notice": request.session.pop("notice", None),
            **work_event_context(events, request.session.get("event_id")),
        }

    def _render_form(
        self,
        request: Request,
        data: RecordFormData,
        context: dict,
        form: dict | None,
        *,
        status_code: int = 200,
    ) -> HTMLResponse:
        """Apresentação: tela de cadastro com os valores informados.

        Args:
            request (Request): Requisição atual.
            data (RecordFormData): Valores a exibir.
            context (dict): Resultado de `_registration_context`.
            form (dict | None): Resultado de load_form; None se o banco falhou ou
                sem evento de trabalho.
            status_code (int): Status da resposta.

        Returns:
            HTMLResponse: Página de cadastro.
        """
        context.update(form=data, read_only=False, opened_at=_opened_at(data))
        if context["work_event"]:
            fiscal_id = request.session.get("fiscal_id")
            context.update(self.form_context(form, data, fiscal_id))
        return render_page(request, self.new_page, context, status_code=status_code)

    def _next_form_url(self, entity_id: int | None) -> str:
        """Endereço do formulário aberto depois de um cadastro.

        Args:
            entity_id (int | None): Entidade do registro gravado.

        Returns:
            str: Endereço relativo ao do envio.
        """
        return self.slug

    # --- Consulta ---

    def show_query(self, request: Request) -> HTMLResponse:
        """Apresentação: lista dos registros do evento de trabalho.

        Args:
            request (Request): Requisição atual.

        Returns:
            HTMLResponse: Página com a lista ou o aviso de falha.
        """
        context = self._query_context(request)
        if context["work_event"]:
            try:
                with closing(self.registration.handler()) as handler:
                    context["records"] = self.list_items(
                        handler, context["work_event"]["ID_EVENTO"]
                    )
            except Error:
                logger.exception("Falha ao listar registros: %s.", self.slug)
                context["form_unavailable"] = True
        return render_page(request, self.list_page, context)

    def show_record(self, request: Request, record_id: int, edit: bool) -> HTMLResponse:
        """Apresentação: um registro, em leitura ou em edição.

        Args:
            request (Request): Requisição atual.
            record_id (int): Registro do endereço.
            edit (bool): Pedido de edição; só vale para a equipe do evento.

        Returns:
            HTMLResponse: Página do registro, ou a lista sem evento de trabalho.

        Raises:
            HTTPException: 404 se o registro não for do evento de trabalho e 503
                se o banco falhar.
        """
        context = self._query_context(request)
        if not context["work_event"]:
            return render_page(request, self.list_page, context)
        event_id = context["work_event"]["ID_EVENTO"]
        row = self._load_record(record_id, event_id)
        data = self.form_values(row)
        form = self.load_form(event_id, data, record_id)
        context["read_only"] = not (edit and context["can_register"])
        context.update(self._record_context(request, row, data, form))
        if context["read_only"] and form is not None:
            context.update(self.reading_context(row, form))
        return render_page(request, self.detail_page, context)

    def save_changes(
        self,
        request: Request,
        record_id: int,
        data: RecordFormData,
        uploads: list[AttachmentUpload],
    ) -> HTMLResponse | RedirectResponse:
        """Transação: grava a edição de um registro e volta à leitura.

        Args:
            request (Request): Requisição atual.
            record_id (int): Registro do endereço.
            data (RecordFormData): Campos enviados.
            uploads (list[AttachmentUpload]): Arquivos novos.

        Returns:
            HTMLResponse | RedirectResponse: Registro em leitura, com o aviso, ou
                a edição com o erro: 400 com dados inválidos e 503 se o banco falhar.

        Raises:
            HTTPException: 403 para quem não é da equipe do evento, 404 se o
                registro não for dele e 503 se o banco falhar na leitura.
        """
        context = self._query_context(request)
        if not context["can_register"]:
            raise HTTPException(403, f"Só a equipe do evento edita {self.the_record}.")
        event_id = context["work_event"]["ID_EVENTO"]
        row = self._load_record(record_id, event_id)
        form = self.load_form(event_id, data, record_id)
        if form is None:
            raise HTTPException(503, "Não foi possível carregar o formulário.")
        registration = self.registration()
        try:
            registration.update(
                record_id, data, event_id, _team_ids(form), form["options"], uploads
            )
        except registration.error as error:
            context.update(
                self._record_context(request, row, data, form),
                read_only=False,
                error=str(error),
                lost_uploads=len(uploads),
            )
            status = 503 if error.unavailable else 400
            return render_page(request, self.detail_page, context, status_code=status)
        text = f"As alterações d{self.the_record} foram gravadas."
        self._notify(request, "atualizad", text)
        return RedirectResponse(str(record_id), status_code=303)

    def show_attachment(
        self,
        request: Request,
        record_id: int,
        attachment_id: int,
        *,
        thumbnail: bool = False,
    ) -> FileResponse:
        """Apresentação: arquivo de um anexo, ou a miniatura dele.

        Args:
            request (Request): Requisição atual.
            record_id (int): Registro do endereço.
            attachment_id (int): Anexo do endereço.
            thumbnail (bool): True para a imagem reduzida.

        Returns:
            FileResponse: Arquivo aberto no navegador ou baixado, conforme o tipo.

        Raises:
            HTTPException: 403 sem evento de trabalho, 404 se o anexo ou o
                arquivo não existir e 503 se o banco falhar.
        """
        work_event = query_event_context(request)["work_event"]
        if not work_event:
            raise HTTPException(403, "Escolha o evento de trabalho para abrir o anexo.")
        try:
            with closing(self.registration.handler()) as handler:
                row = handler.get_attachment(record_id, attachment_id)
        except Error as error:
            raise HTTPException(503, "Não foi possível consultar o anexo.") from error
        if row is None or row["ID_EVENTO"] != work_event["ID_EVENTO"]:
            raise HTTPException(404, "Anexo não encontrado no evento de trabalho.")
        respond = thumbnail_response if thumbnail else attachment_response
        return respond(row, self.registration.attachments())

    def _query_context(self, request: Request) -> dict:
        """Acesso: evento de trabalho e menus das telas de consulta.

        Args:
            request (Request): Requisição atual.

        Returns:
            dict: `page`, evento de trabalho, `can_register` e aviso.
        """
        return {
            "page": self,
            "query_type": self.slug,
            "return_route": self.routes["query"],
            "notice": request.session.pop("notice", None),
            **query_event_context(request),
        }

    def _load_record(self, record_id: int, event_id: int) -> DbRow:
        """Coleta: lê um registro, desde que seja do evento de trabalho.

        Args:
            record_id (int): Registro do endereço.
            event_id (int): Evento de trabalho.

        Returns:
            DbRow: Registro lido por RecordHandler.get_record.

        Raises:
            HTTPException: 404 se não for do evento e 503 se o banco falhar.
        """
        try:
            with closing(self.registration.handler()) as handler:
                row = handler.get_record(record_id)
        except Error as error:
            raise HTTPException(
                503, f"Não foi possível consultar {self.the_record}."
            ) from error
        if row is None or row["ID_EVENTO"] != event_id:
            raise HTTPException(
                404,
                f"{self.singular.capitalize()} não encontrad{self.gender} "
                "no evento de trabalho.",
            )
        return row

    def _record_context(
        self, request: Request, row: DbRow, data: RecordFormData, form: dict | None
    ) -> dict:
        """Manipulação: dados do detalhe de um registro.

        Args:
            request (Request): Requisição atual.
            row (DbRow): Registro gravado.
            data (RecordFormData): Valores a exibir: os gravados ou os enviados.
            form (dict | None): Resultado de load_form.

        Returns:
            dict: Identificador, valores, anexos e contexto do formulário.
        """
        id_column = self.registration.handler.attachment.ID_COLUMN
        return {
            "record_id": row[self.registration.handler.record.ID_COLUMN],
            "form": data,
            "opened_at": row["DH_CRIACAO"].astimezone(TIMEZONE),
            "attachments": attachment_items(row.get("ANEXOS", []), id_column),
            **self.form_context(form, data, request.session.get("fiscal_id")),
        }

    def _notify(self, request: Request, participle: str, text: str) -> None:
        """Interação: guarda o aviso de sucesso para a próxima tela.

        Args:
            request (Request): Requisição atual.
            participle (str): O que ocorreu, sem a última letra: "cadastrad".
            text (str): Texto do aviso.

        Returns:
            None.
        """
        title = f"{self.singular.capitalize()} {participle}{self.gender}"
        notify(request, title, text)

    # --- Formulário ---

    def load_form(
        self, event_id: int, data: RecordFormData, record_id: int | None = None
    ) -> dict | None:
        """Coleta: lê o evento, a equipe, as listas e a entidade escolhida.

        Args:
            event_id (int): Evento de trabalho.
            data (RecordFormData): Valores do formulário.
            record_id (int | None): Registro em consulta ou edição.

        Returns:
            dict | None: `event`, `team`, `options`, `entity`, `responsibles` e o
                que `load_extras` acrescentar; None se o banco falhar.
        """
        entity_id = chosen_entity_id(data)
        try:
            with closing(EventHandler()) as events:
                event = events.get_event(event_id)
                team = events.list_team(event_id)
            with closing(self.registration.handler()) as handler:
                return {
                    "event": event,
                    "team": team,
                    "options": {
                        "profiles": handler.list_profiles(),
                        "application_types": handler.list_application_types(),
                        **self.load_options(handler, event_id, data),
                    },
                    "entity": handler.get_entity(entity_id) if entity_id else None,
                    "responsibles": handler.list_responsibles(event_id, entity_id)
                    if entity_id
                    else [],
                    **self.load_extras(handler, event_id, record_id),
                }
        except Error:
            logger.exception("Falha ao carregar o formulário: %s.", self.slug)
            return None

    @abstractmethod
    def load_options(
        self, handler: RecordHandler, event_id: int, data: RecordFormData
    ) -> dict[str, list[DbRow]]:
        """Coleta: lê as listas próprias do formulário.

        Args:
            handler (RecordHandler): Handler do módulo, com a conexão em uso.
            event_id (int): Evento de trabalho.
            data (RecordFormData): Valores do formulário.

        Returns:
            dict[str, list[DbRow]]: Listas que se somam a `options`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """

    def load_extras(
        self, handler: RecordHandler, event_id: int, record_id: int | None
    ) -> dict[str, Sequence[DbRow]]:
        """Coleta: lê outros dados que só o formulário do módulo usa.

        Args:
            handler (RecordHandler): Handler do módulo, com a conexão em uso.
            event_id (int): Evento de trabalho.
            record_id (int | None): Registro em consulta ou edição.

        Returns:
            dict[str, Sequence[DbRow]]: Chaves a somar ao formulário; vazio por
                padrão.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        return {}

    def form_context(
        self, form: dict | None, data: RecordFormData, fiscal_id: int | None
    ) -> dict:
        """Manipulação: prepara os dados lidos para o template do formulário.

        Args:
            form (dict | None): Resultado de load_form.
            data (RecordFormData): Valores a exibir.
            fiscal_id (int | None): Fiscal da sessão, incluído no cadastro novo.

        Returns:
            dict: Contexto do template, ou `form_unavailable` se o banco falhou.
        """
        if form is None:
            return {"form_unavailable": True}
        return {
            **form,
            "chosen_fiscais": chosen_fiscal_ids(data.fiscal_ids, fiscal_id),
            "entity": entity_json(form["entity"]) if form["entity"] else None,
            "responsibles": [responsible_json(row) for row in form["responsibles"]],
            "attachment_rules": attachment_rules(),
        }

    @abstractmethod
    def form_values(self, row: DbRow) -> RecordFormData:
        """Manipulação: converte um registro gravado em valores do formulário.

        Args:
            row (DbRow): Registro lido por RecordHandler.get_record.

        Returns:
            RecordFormData: Valores para exibir ou editar.
        """

    @abstractmethod
    def list_items(self, handler: RecordHandler, event_id: int) -> list[DbRow]:
        """Coleta: registros do evento prontos para o cartão da lista.

        Args:
            handler (RecordHandler): Handler do módulo.
            event_id (int): Evento de trabalho.

        Returns:
            list[DbRow]: Linhas de list_records com os textos do cartão.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """

    def reading_context(self, row: DbRow, form: dict) -> dict:
        """Manipulação: dados exibidos só na leitura de um registro.

        Args:
            row (DbRow): Registro gravado.
            form (dict): Resultado de load_form.

        Returns:
            dict: Contexto a somar; vazio por padrão.
        """
        return {}


class PlacedRecordPages(RecordPages):
    """Telas dos registros com ponto e situação: emissão suspeita e incidente.

    Attributes:
        kind_column (str): Coluna do tipo exibido no cartão da lista.
        location_column (str): Coluna do local ou referência.
    """

    kind_column: ClassVar[str]
    location_column: ClassVar[str]

    def load_options(
        self, handler: TicketedRecordHandler, event_id: int, data: PlacedRecordFormData
    ) -> dict[str, list[DbRow]]:
        """Coleta: lê as situações e os municípios do formulário.

        Args:
            handler (TicketedRecordHandler): Handler do módulo.
            event_id (int): Evento de trabalho.
            data (PlacedRecordFormData): Valores do formulário.

        Returns:
            dict[str, list[DbRow]]: `statuses` e `municipalities`.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        code = chosen_municipality_code(data.municipality_ibge_code)
        return {
            "statuses": handler.list_statuses(),
            "municipalities": municipality_options(handler, event_id, code),
        }

    def list_items(self, handler: TicketedRecordHandler, event_id: int) -> list[DbRow]:
        """Coleta: registros do evento com os textos do cartão.

        Args:
            handler (TicketedRecordHandler): Handler do módulo.
            event_id (int): Evento de trabalho.

        Returns:
            list[DbRow]: Linhas de list_records com `id`, `kind`, `status`,
                `location`, `municipality` ("Cidade/UF") e `date`, no horário de
                Brasília.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """
        kinds = self.list_kinds(handler)
        statuses = {
            row["CO_SITUACAO"]: row["DE_SITUACAO"] for row in handler.list_statuses()
        }
        municipalities = {
            row["CO_MUNICIPIO_IBGE"]: f"{row['NO_MUNICIPIO']}/{row['SG_UF']}"
            for row in handler.list_municipalities(event_id)
        }
        return [
            {
                **row,
                "id": row[handler.record.ID_COLUMN],
                "kind": kinds.get(row[self.kind_column], row[self.kind_column]),
                "status": statuses.get(row["CO_SITUACAO"], row["CO_SITUACAO"]),
                "location": row[self.location_column],
                "municipality": municipalities.get(row["CO_MUNICIPIO_IBGE"], ""),
                "date": row[handler.list_order].astimezone(TIMEZONE),
            }
            for row in handler.list_records(event_id)
        ]

    def _record_context(
        self, request: Request, row: DbRow, data: RecordFormData, form: dict | None
    ) -> dict:
        """Manipulação: soma ao detalhe a situação, que só o ticket muda.

        Args:
            request (Request): Requisição atual.
            row (DbRow): Registro gravado.
            data (RecordFormData): Valores a exibir: os gravados ou os enviados.
            form (dict | None): Resultado de load_form.

        Returns:
            dict: O de RecordPages com `status_code` (CO_SITUACAO).
        """
        context = super()._record_context(request, row, data, form)
        return {**context, "status_code": row["CO_SITUACAO"]}

    @abstractmethod
    def list_kinds(self, handler: TicketedRecordHandler) -> dict[str, str]:
        """Coleta: descrição de cada valor de `kind_column`.

        Args:
            handler (TicketedRecordHandler): Handler do módulo.

        Returns:
            dict[str, str]: Descrição por código.

        Raises:
            psycopg.Error: Se a consulta ao PostgreSQL falhar.
        """

    def _place_values(self, row: DbRow) -> dict[str, str]:
        """Manipulação: valores do ponto de um registro gravado.

        Args:
            row (DbRow): Registro lido por RecordHandler.get_record.

        Returns:
            dict[str, str]: Campos de PlacedRecordFormData.
        """
        return {
            "municipality_ibge_code": str(row["CO_MUNICIPIO_IBGE"]),
            "location": row[self.location_column],
            "latitude": as_number(row["VR_LATITUDE"]),
            "longitude": as_number(row["VR_LONGITUDE"]),
        }


def _team_ids(form: dict) -> list[int]:
    """Manipulação: IDs da equipe do evento.

    Args:
        form (dict): Resultado de RecordPages.load_form.

    Returns:
        list[int]: ID_FISCAL de cada integrante.
    """
    return [fiscal["ID_FISCAL"] for fiscal in form["team"]]


def _opened_at(data: RecordFormData) -> datetime:
    """Manipulação: momento em que o formulário foi aberto.

    Args:
        data (RecordFormData): Valores do formulário; na abertura, sem ele.

    Returns:
        datetime: O enviado pelo formulário ou, se faltar ou for inválido, agora.
    """
    try:
        return datetime.fromisoformat(data.opened_at).astimezone(TIMEZONE)
    except ValueError:
        return datetime.now(TIMEZONE)
