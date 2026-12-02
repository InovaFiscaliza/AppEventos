// Scripts da aplicação.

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

    const profileMenu = document.querySelector(".app-perfil-menu");
    if (profileMenu) {
        document.addEventListener("click", (event) => {
            if (!profileMenu.contains(event.target)) profileMenu.open = false;
        });
        profileMenu.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && profileMenu.open) {
                profileMenu.open = false;
                profileMenu.querySelector("summary").focus();
            }
        });

        // O clique mantém aberto o menu que o mouse abriu.
        let openedByMouse = false;

        profileMenu.addEventListener("pointerenter", (event) => {
            if (event.pointerType !== "mouse" || profileMenu.open) return;
            profileMenu.open = true;
            openedByMouse = true;
        });

        profileMenu.addEventListener("pointerleave", () => {
            if (!openedByMouse) return;
            profileMenu.open = false;
            openedByMouse = false;
        });

        profileMenu.querySelector("summary").addEventListener("click", (event) => {
            if (!openedByMouse) return;
            event.preventDefault();
            openedByMouse = false;
        });

        profileMenu.addEventListener("toggle", () => {
            if (!profileMenu.open) openedByMouse = false;
        });
    }

    // O servidor só inclui o aviso na página quando há um resultado de cadastro a exibir.
    document.querySelector("#aviso-cadastro")?.showModal();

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
