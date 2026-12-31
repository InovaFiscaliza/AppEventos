// Scripts da aplicação.

/** Depois disto, um envio que grava também pode ser interrompido. */
const SLOW_RESPONSE_MS = 15000;

/**
 * Mostra o diálogo de carregamento em todo envio de formulário, até a página
 * seguinte chegar. O texto vem de data-carregando* (loading_dialog.html) ou, sem
 * eles, do método: GET pesquisa, POST salva.
 */
function setUpLoading() {
    const dialog = document.getElementById("carregando");
    const text = document.getElementById("carregando-texto");
    const actions = dialog.querySelector(".acoes");
    let slowResponse;

    const close = () => {
        clearTimeout(slowResponse);
        dialog.close();
    };
    const cancel = () => {
        window.stop();
        close();
    };

    // No window, depois das conferências de cada formulário, que podem barrar o envio.
    window.addEventListener("submit", (event) => {
        const form = event.target;
        const method = event.submitter?.formMethod || form.method;
        if (event.defaultPrevented || method === "dialog") return;

        const isSearch = method === "get";
        const { carregando, carregandoTexto, carregandoCancela } = form.dataset;
        document.getElementById("carregando-titulo").textContent =
            carregando || (isSearch ? "Pesquisando" : "Salvando");
        text.textContent = carregandoTexto || "Aguarde um instante…";
        actions.hidden = !isSearch && carregandoCancela === undefined;
        dialog.showModal();
        if (!actions.hidden) return;
        // O servidor pode já ter gravado: a saída só aparece se a resposta não vier.
        slowResponse = setTimeout(() => {
            text.textContent = "Está demorando mais que o normal. Se cancelar, confira na Consulta "
                + "se os dados foram gravados antes de tentar de novo.";
            actions.hidden = false;
        }, SLOW_RESPONSE_MS);
    });
    dialog.addEventListener("cancel", (event) => {
        event.preventDefault();
        if (!actions.hidden) cancel();
    });
    document.getElementById("carregando-cancelar").addEventListener("click", cancel);
    // Ao voltar pelo histórico, a página pode reaparecer com o diálogo aberto.
    window.addEventListener("pageshow", (event) => {
        if (event.persisted) close();
    });
}

/**
 * Menu suspenso do cabeçalho (submenus e perfil): um <details> que também abre ao
 * passar o mouse e fecha com Esc, com o clique fora ou quando o foco sai dele.
 * @param {HTMLDetailsElement} menu Menu com data-menu-cabecalho.
 */
function setUpHeaderMenu(menu) {
    const summary = menu.querySelector("summary");
    // O clique mantém aberto o menu que o mouse abriu.
    let openedByMouse = false;

    document.addEventListener("click", (event) => {
        if (!menu.contains(event.target)) menu.open = false;
    });
    // No documento: o menu aberto pelo mouse não tem o foco.
    document.addEventListener("keydown", (event) => {
        if (event.key !== "Escape" || !menu.open) return;
        if (menu.contains(document.activeElement)) summary.focus();
        menu.open = false;
    });
    menu.addEventListener("focusout", (event) => {
        if (event.relatedTarget && !menu.contains(event.relatedTarget)) menu.open = false;
    });

    menu.addEventListener("pointerenter", (event) => {
        if (event.pointerType !== "mouse" || menu.open) return;
        menu.open = true;
        openedByMouse = true;
    });
    menu.addEventListener("pointerleave", () => {
        if (openedByMouse) menu.open = false;
    });
    summary.addEventListener("click", (event) => {
        if (!openedByMouse) return;
        event.preventDefault();
        openedByMouse = false;
    });
    menu.addEventListener("toggle", () => {
        if (!menu.open) openedByMouse = false;
    });
    // Ao voltar pelo histórico, a página não reaparece com o menu aberto.
    window.addEventListener("pagehide", () => {
        menu.open = false;
    });
}

// O seletor de evento grava o evento de trabalho assim que muda.
// Opções com data-url abrem a tela correspondente.
document.addEventListener("DOMContentLoaded", () => {
    // Painéis <details data-fecha-fora> (pesquisa de eventos) fecham com Esc ou clique fora.
    for (const panel of document.querySelectorAll("details[data-fecha-fora]")) {
        const summary = panel.querySelector("summary");
        document.addEventListener("click", (event) => {
            if (panel.open && !panel.contains(event.target)) panel.open = false;
        });
        panel.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && panel.open) {
                panel.open = false;
                summary.focus();
            }
        });
    }

    // Botões com data-abre-dialogo abrem o <dialog> de mesmo id (ex.: excluir evento).
    for (const button of document.querySelectorAll("[data-abre-dialogo]")) {
        const dialog = document.getElementById(button.dataset.abreDialogo);
        if (dialog) button.addEventListener("click", () => dialog.showModal());
    }

    setUpLoading();

    for (const eventSelect of document.querySelectorAll("#evento")) {
        eventSelect.addEventListener("change", () => {
            const url = eventSelect.selectedOptions[0]?.dataset.url;
            if (url) {
                window.location.href = url;
            } else if (eventSelect.form.dataset.selecaoHabilitada === "true") {
                eventSelect.form.requestSubmit();
            }
        });
    }

    document.querySelectorAll("[data-menu-cabecalho]").forEach(setUpHeaderMenu);

    // O servidor só inclui o aviso na página quando há um resultado de cadastro a exibir.
    document.querySelector("#aviso")?.showModal();

    // showModal() prende o foco no menu, fecha com Esc e bloqueia o fundo.
    const menuButton = document.querySelector("#botao-menu");
    const sideMenu = document.querySelector("#menu-lateral");
    if (menuButton && sideMenu) {
        menuButton.addEventListener("click", () => {
            sideMenu.showModal();
            menuButton.setAttribute("aria-expanded", "true");
        });

        // O fundo escuro faz parte do dialog: o clique nele tem o próprio dialog como alvo.
        sideMenu.addEventListener("click", (event) => {
            const { left, right } = sideMenu.getBoundingClientRect();
            const isOutsideMenu = event.clientX < left || event.clientX > right;
            if (event.target === sideMenu && isOutsideMenu) sideMenu.close();
        });

        sideMenu.querySelector("#menu-lateral-fechar").addEventListener("click", () => {
            sideMenu.close();
        });

        // Dispara em qualquer fechamento, inclusive por Esc.
        sideMenu.addEventListener("close", () => {
            menuButton.setAttribute("aria-expanded", "false");
        });

        // Evita reencontrar o menu aberto ao usar o botão Voltar do navegador.
        window.addEventListener("pagehide", () => sideMenu.close());
    }
});
