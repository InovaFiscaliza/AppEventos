/**
 * Listas montadas por campos e um botão de adicionar (faixas de etiquetas,
 * etiquetas do teste e frequências): o lápis de um item devolve os valores dele
 * aos campos, e o botão passa a salvar a alteração no mesmo lugar da lista.
 *
 * O item só muda quando a alteração é salva: Esc ou o lápis de novo desistem. O
 * envio do formulário salva a alteração em curso, ou para no erro dela.
 */
(() => {
    "use strict";

    const EDITING_CLASS = "item-em-edicao";
    const SAVE_LABEL = "Salvar alteração";

    /**
     * Cria o botão de editar; o clique é tratado pela lista.
     * @param {string} label Descrição lida pelo leitor de tela.
     * @returns {HTMLButtonElement} Botão com o lápis.
     */
    function editButton(label) {
        const button = document.createElement("button");
        Object.assign(button, { type: "button", className: "botao-linha icone-editar teste-editar", title: label });
        button.setAttribute("aria-label", label);
        return button;
    }

    /**
     * Mostra no botão de adicionar que ele salva a alteração, ou desfaz isso.
     * @param {HTMLButtonElement} button Botão com texto, ou só com ícone e aria-label.
     * @param {boolean} isEditing Se há um item em edição.
     */
    function toggleAddButton(button, isEditing) {
        const isIconOnly = button.hasAttribute("aria-label");
        button.dataset.textoAdicionar ??= isIconOnly ? button.title : button.textContent;
        const text = isEditing ? SAVE_LABEL : button.dataset.textoAdicionar;
        if (isIconOnly) {
            button.title = text;
            button.setAttribute("aria-label", text);
        } else {
            button.textContent = text;
            button.classList.toggle("icone-adicionar", !isEditing);
            button.classList.toggle("icone-editar", isEditing);
        }
    }

    /**
     * Liga a edição a uma lista.
     * @param {object} options
     * @param {HTMLElement} options.list Elemento que contém os itens.
     * @param {string} options.itemSelector Seletor de um item.
     * @param {(item: HTMLElement) => HTMLElement} options.getEntry Caixa dos campos do item.
     * @param {(entry: HTMLElement) => HTMLButtonElement} options.getAddButton Botão de adicionar.
     * @param {(item: HTMLElement, entry: HTMLElement) => void} options.fill Leva os valores do item aos campos.
     * @param {(entry: HTMLElement) => void} options.clear Esvazia os campos na desistência.
     * @returns {{current: () => HTMLElement|null, place: (item: HTMLElement, parent: HTMLElement) => void}}
     *     `current`, o item em edição, que as conferências ignoram; `place` põe o
     *     item novo no lugar dele ou, sem edição em `parent`, no fim de `parent`.
     */
    function setup({ list, itemSelector, getEntry, getAddButton, fill, clear }) {
        let current = null;
        let entry = null;

        const pencil = (item) => item.querySelector(".teste-editar");

        /** Encerra a edição; os campos ficam como estão. */
        function finish() {
            current.classList.remove(EDITING_CLASS);
            pencil(current).setAttribute("aria-pressed", "false");
            toggleAddButton(getAddButton(entry), false);
            entry.removeEventListener("keydown", cancelOnEscape);
            current = null;
        }

        /** Desiste da edição: o item fica como estava, e os campos, vazios. */
        function cancel() {
            finish();
            clear(entry);
        }

        /** @param {KeyboardEvent} event Tecla nos campos do item em edição. */
        function cancelOnEscape(event) {
            if (event.key !== "Escape") return;
            const button = pencil(current);
            event.preventDefault();
            cancel();
            button.focus();
        }

        /** @param {HTMLElement} item Item que volta aos campos. */
        function start(item) {
            if (current) cancel();
            current = item;
            entry = getEntry(item);
            item.classList.add(EDITING_CLASS);
            pencil(item).setAttribute("aria-pressed", "true");
            toggleAddButton(getAddButton(entry), true);
            entry.addEventListener("keydown", cancelOnEscape);
            fill(item, entry);
        }

        list.addEventListener("click", (event) => {
            const item = event.target.closest(itemSelector);
            if (!item) return;
            if (event.target.closest(".teste-editar")) {
                if (item === current) cancel();
                else start(item);
            } else if (item === current && event.target.closest(".teste-remover")) {
                cancel();
            }
        });

        // Na captura, antes das conferências do formulário.
        list.closest("form").addEventListener("submit", (event) => {
            if (!current || !entry.offsetParent) return;
            getAddButton(entry).click();
            if (!current) return;
            event.preventDefault();
            event.stopImmediatePropagation();
        }, { capture: true });

        return {
            current: () => current,
            place(item, parent) {
                if (current && parent.contains(current)) {
                    const edited = current;
                    finish();
                    edited.replaceWith(item);
                } else {
                    parent.append(item);
                }
            },
        };
    }

    window.EditableList = { editButton, setup };
})();
