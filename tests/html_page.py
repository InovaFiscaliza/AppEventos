"""Leitura do HTML pelo que o usuário vê, sem depender da marcação."""

from html.parser import HTMLParser
from typing import Literal
from urllib.parse import urlsplit

# Elementos sem fechamento, que não entram na pilha de abertos.
_VOID = {"area", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source"}
# Conteúdo que o navegador não mostra como texto.
_INVISIBLE = {"script", "style", "template"}
# Entradas que são botões, não valores.
_BUTTON_INPUTS = {"submit", "button", "reset", "image"}
# Efeito de um elemento sobre o conteúdo: ocultar, recolher ou desativar.
_Effect = Literal["hide", "collapse", "disable"] | None


class HtmlPage(HTMLParser):
    """Reúne o texto, os links, os campos e os menus de uma página.

    Os campos são identificados pelo ``name`` ou, sem ele, pelo ``id``, como
    os que o JavaScript lê e envia. Com ``within``, só o conteúdo do elemento
    com esse ``id`` é lido, como um aviso ou um formulário. O que fica oculto
    (atributo ``hidden`` ou ``<details>`` fechado, salvo o título) não entra no
    texto, e os campos dali entram em ``hidden_fields``.

    Attributes:
        text (str): Texto visível, com os espaços normalizados.
        links (set[str]): Caminhos de todos os links, sem o servidor e com a
            query string, se houver.
        link_targets (dict[str, str]): Caminho de cada link pelo nome que o
            leitor de tela anuncia: o ``aria-label`` ou, sem ele, o texto.
        forms (set[str]): Caminhos para onde os formulários enviam.
        scripts (set[str]): Caminhos dos scripts carregados pela página.
        fields (dict[str, list[str]]): Valores que cada campo mostra: o
            ``value`` das entradas (caixas de seleção só quando marcadas), as
            opções marcadas de cada lista (a primeira, se nenhuma for) e o
            texto das áreas de texto.
        options (dict[str, dict[str, str]]): Rótulo de cada opção, pelo valor,
            em cada lista, em cada grupo de botões de rádio ou caixas de
            seleção (o texto do ``<label>`` que envolve a entrada) e em cada
            grupo de botões de envio com ``name``.
        required (set[str]): Campos obrigatórios.
        disabled_fields (set[str]): Campos desativados, por si ou pelo
            ``<fieldset disabled>`` em que estão.
        hidden_fields (set[str]): Campos dentro de um elemento oculto.
        buttons (list[str]): Nome de cada botão: o ``aria-label`` ou, sem ele,
            o texto.
        button_forms (dict[str, str]): ``id`` do formulário que cada botão
            envia, pelo nome dele: o do atributo ``form`` ou o do formulário em
            volta.
        statuses (list[str]): Texto de cada região ``role="status"``, como as
            contagens.
        alerts (list[str]): Texto de cada região ``role="alert"``, como as
            mensagens de erro; as vazias, que o JavaScript preenche, também.
        data (list[dict[str, str]]): Dados que a página entrega ao JavaScript:
            cada elemento com atributos ``data-*``, na ordem da página, com
            esses atributos, ``name`` e ``value`` se houver e, em ``text``, o
            texto dentro dele, mesmo oculto.
        menus (dict[str, dict[str, str | None]]): Opções de cada ``<nav>`` com
            ``aria-label``, na ordem da página: rótulo e caminho do link, ou
            None quando a opção está bloqueada.
        current (dict[str, str]): Rótulo da opção marcada como página atual
            em cada menu.
    """

    def __init__(self, html: str, within: str | None = None) -> None:
        super().__init__()
        self.links: set[str] = set()
        self.link_targets: dict[str, str] = {}
        self.forms: set[str] = set()
        self.scripts: set[str] = set()
        self.fields: dict[str, list[str]] = {}
        self.options: dict[str, dict[str, str]] = {}
        self.required: set[str] = set()
        self.disabled_fields: set[str] = set()
        self.hidden_fields: set[str] = set()
        self.buttons: list[str] = []
        self.button_forms: dict[str, str] = {}
        # Formulários abertos: profundidade e id.
        self._forms_open: list[tuple[int, str]] = []
        self.statuses: list[str] = []
        self.alerts: list[str] = []
        self.data: list[dict[str, str]] = []
        # Elementos com data-* ainda abertos: (profundidade, registro, palavras).
        self._data_open: list[tuple[int, dict[str, str], list[str]]] = []
        self.menus: dict[str, dict[str, str | None]] = {}
        self.current: dict[str, str] = {}
        self._within = within
        # Profundidade do elemento lido com `within`; None fora dele.
        self._inside: int | None = None if within else 0
        self._words: list[str] = []
        # Elementos abertos e o efeito de cada um sobre o conteúdo.
        self._open: list[tuple[str, _Effect]] = []
        self._menu: str | None = None
        # Elementos em leitura: (profundidade, dados, palavras).
        self._option: tuple[int, tuple[str | None, bool], list[str]] | None = None
        self._link: tuple[int, str, list[str], str] | None = None
        # Botão em leitura: profundidade, rótulo acessível, palavras, o par
        # (name, value) se o botão envia um valor e o formulário que ele envia.
        self._button: tuple[int, str, list[str], tuple[str, str] | None, str] | None = (
            None
        )
        # Região role="status" ou "alert" em leitura: profundidade, lista e palavras.
        self._status: tuple[int, list[str], list[str]] | None = None
        self._select: tuple[str, bool] | None = None
        self._select_option: tuple[str, bool, list[str]] | None = None
        self._selected: list[str] = []
        self._textarea: tuple[str, list[str]] | None = None
        # <label> aberto: profundidade, escolhas que ele envolve e palavras.
        self._label: tuple[int, list[tuple[str, str]], list[str]] | None = None
        self.feed(html)
        self.close()
        self.text = " ".join(self._words)

    def data_values(self, attribute: str) -> list[str]:
        """Valores do atributo data-* pedido, na ordem da página."""
        return [item[attribute] for item in self.data if attribute in item]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        if self._inside is None and attributes.get("id") == self._within:
            self._inside = len(self._open) + 1
        if tag in _VOID:
            if self._inside is not None:
                self._read_data(attributes)
                if tag == "input":
                    self._read_input(attributes)
            return
        self._open.append((tag, self._effect(tag, attributes)))
        if self._inside is None:
            return
        depth = len(self._open)
        if record := self._read_data(attributes):
            self._data_open.append((depth, record, []))
        href = attributes.get("href")
        path = self._path(href) if href else None
        if tag == "a" and path:
            self.links.add(path)
            self._link = (depth, path, [], attributes.get("aria-label") or "")
        role = attributes.get("role")
        if role in ("status", "alert") and not self._status:
            target = self.statuses if role == "status" else self.alerts
            self._status = (depth, target, [])
        if tag == "script" and attributes.get("src"):
            self.scripts.add(urlsplit(attributes["src"]).path)
        if tag == "form":
            self._forms_open.append((depth, attributes.get("id") or ""))
            if attributes.get("action"):
                self.forms.add(urlsplit(attributes["action"]).path)
        if tag == "button":
            name = attributes.get("name")
            choice = (name, attributes.get("value") or "") if name else None
            enclosing = self._forms_open[-1][1] if self._forms_open else ""
            target = attributes.get("form") or enclosing
            label = attributes.get("aria-label") or ""
            self._button = (depth, label, [], choice, target)
        if tag == "select":
            self._start_field(attributes)
            key = self._key(attributes)
            self.options[key] = {}
            self._select = (key, "multiple" in attributes)
            self._selected = []
        if tag == "option" and self._select:
            value = attributes.get("value") or ""
            self._select_option = (value, "selected" in attributes, [])
        if tag == "textarea":
            self._start_field(attributes)
            self._textarea = (self._key(attributes), [])
        if tag == "label" and not self._label:
            self._label = (depth, [], [])
        if tag == "nav" and attributes.get("aria-label"):
            self._menu = attributes["aria-label"]
            self.menus[self._menu] = {}
        blocked = "modulo-opcao-bloqueada" in (attributes.get("class") or "")
        if self._menu and not self._option and ((tag == "a" and path) or blocked):
            is_current = attributes.get("aria-current") == "page"
            self._option = (depth, (None if blocked else path, is_current), [])

    def handle_endtag(self, tag: str) -> None:
        if tag not in (name for name, _ in self._open):
            return
        while self._open:
            depth = len(self._open)
            closed, _ = self._open.pop()
            self._close(closed, depth)
            if closed == tag:
                break

    def handle_data(self, data: str) -> None:
        if self._inside is None:
            return
        words = data.split()
        for reading in (self._option, self._link, self._button, self._select_option):
            if reading:
                reading[2].extend(words)
        if self._textarea:
            self._textarea[1].append(data)
        if self._status:
            self._status[2].extend(words)
        if self._label:
            self._label[2].extend(words)
        for _, _, data_words in self._data_open:
            data_words.extend(words)
        if not self._is_hidden():
            self._words.extend(words)

    # --- Leitura dos elementos ---

    def _close(self, tag: str, depth: int) -> None:
        """Registra o elemento que termina na profundidade informada."""
        if self._inside is None:
            return
        if self._option and self._menu and depth == self._option[0]:
            _, (path, is_current), words = self._option
            label = " ".join(words)
            self.menus[self._menu][label] = path
            if is_current:
                self.current[self._menu] = label
            self._option = None
        if self._link and depth == self._link[0]:
            _, path, words, label = self._link
            self.link_targets[label or " ".join(words)] = path
            self._link = None
        while self._data_open and self._data_open[-1][0] >= depth:
            _, record, words = self._data_open.pop()
            record["text"] = " ".join(words)
        if self._label and depth == self._label[0]:
            _, choices, words = self._label
            for key, value in choices:
                self.options[key][value] = " ".join(words)
            self._label = None
        if self._status and depth == self._status[0]:
            _, target, status_words = self._status
            target.append(" ".join(status_words))
            self._status = None
        if self._button and depth == self._button[0]:
            _, label, words, choice, target = self._button
            name = label or " ".join(words)
            self.buttons.append(name)
            if target:
                self.button_forms[name] = target
            if choice:
                self.options.setdefault(choice[0], {})[choice[1]] = name
            self._button = None
        if tag == "option" and self._select and self._select_option:
            value, is_selected, words = self._select_option
            self.options[self._select[0]][value] = " ".join(words)
            if is_selected:
                self._selected.append(value)
            self._select_option = None
        if tag == "select" and self._select:
            key, is_multiple = self._select
            # Numa lista simples sem opção marcada, vale a primeira. Com mais de
            # uma marcada, todas aparecem, para o teste acusar o erro do template.
            first = [] if is_multiple else list(self.options[key])[:1]
            self.fields.setdefault(key, []).extend(self._selected or first)
            self._select = None
        if tag == "textarea" and self._textarea:
            key, parts = self._textarea
            self.fields.setdefault(key, []).append("".join(parts))
            self._textarea = None
        if self._forms_open and depth == self._forms_open[-1][0]:
            self._forms_open.pop()
        if tag == "nav":
            self._menu = None
        if self._within and depth == self._inside:
            self._inside = None

    def _read_input(self, attributes: dict[str, str | None]) -> None:
        """Registra o valor de uma entrada, ou o rótulo se for um botão."""
        kind = attributes.get("type") or "text"
        if kind in _BUTTON_INPUTS:
            self.buttons.append(attributes.get("value") or "")
            return
        self._start_field(attributes)
        key = self._key(attributes)
        value = attributes.get("value")
        if kind in ("checkbox", "radio"):
            value = "on" if value is None else value
            self.options.setdefault(key, {})[value] = ""
            if self._label:
                self._label[1].append((key, value))
            if "checked" not in attributes:
                return
        self.fields.setdefault(key, []).append(value or "")

    def _read_data(self, attributes: dict[str, str | None]) -> dict[str, str] | None:
        """Registra os atributos data-* do elemento, se ele tiver algum."""
        record = {
            key: value or ""
            for key, value in attributes.items()
            if key.startswith("data-") or (key in ("name", "value") and value)
        }
        if not any(key.startswith("data-") for key in record):
            return None
        self.data.append(record)
        return record

    def _start_field(self, attributes: dict[str, str | None]) -> None:
        """Marca o campo como obrigatório, desativado ou oculto."""
        key = self._key(attributes)
        if "required" in attributes:
            self.required.add(key)
        if "disabled" in attributes or any(
            effect == "disable" for _, effect in self._open
        ):
            self.disabled_fields.add(key)
        if "hidden" in attributes or self._is_hidden():
            self.hidden_fields.add(key)

    def _is_hidden(self) -> bool:
        """Indica se o conteúdo em leitura está oculto para o usuário."""
        for index, (_, effect) in enumerate(self._open):
            if effect == "hide":
                return True
            # Do <details> fechado, só o título (<summary>) aparece.
            following = self._open[index + 1 : index + 2]
            if effect == "collapse" and [tag for tag, _ in following] != ["summary"]:
                return True
        return False

    @staticmethod
    def _effect(tag: str, attributes: dict[str, str | None]) -> _Effect:
        """Efeito do elemento sobre o que está dentro dele."""
        if tag in _INVISIBLE or "hidden" in attributes:
            return "hide"
        if tag == "details" and "open" not in attributes:
            return "collapse"
        if tag == "fieldset" and "disabled" in attributes:
            return "disable"
        return None

    @staticmethod
    def _path(href: str) -> str:
        """Caminho do link, sem o servidor, com a query string se houver."""
        parts = urlsplit(href)
        return f"{parts.path}?{parts.query}" if parts.query else parts.path

    @staticmethod
    def _key(attributes: dict[str, str | None]) -> str:
        """Identifica o campo pelo name ou, sem ele, pelo id."""
        return attributes.get("name") or attributes.get("id") or ""
