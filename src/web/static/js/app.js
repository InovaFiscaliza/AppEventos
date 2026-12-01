// Scripts da aplicação.

// Opções com data-url (ex.: "+ Criar Evento") abrem a tela correspondente.
document.addEventListener("DOMContentLoaded", () => {
    for (const campo of document.querySelectorAll("#evento")) {
        campo.addEventListener("change", () => {
            const url = campo.selectedOptions[0]?.dataset.url;
            if (url) {
                window.location.href = url;
            } else if (campo.form.dataset.selecaoHabilitada === "true") {
                campo.form.requestSubmit();
            }
        });
    }

    const menuPerfil = document.querySelector(".app-perfil-menu");
    if (menuPerfil) {
        document.addEventListener("click", (evento) => {
            if (!menuPerfil.contains(evento.target)) menuPerfil.open = false;
        });
        menuPerfil.addEventListener("keydown", (evento) => {
            if (evento.key === "Escape" && menuPerfil.open) {
                menuPerfil.open = false;
                menuPerfil.querySelector("summary").focus();
            }
        });

            // O clique mantém aberto o menu que o mouse abriu.
        let abertoPeloMouse = false;

        menuPerfil.addEventListener("pointerenter", (evento) => {
            if (evento.pointerType !== "mouse" || menuPerfil.open) return;
            menuPerfil.open = true;
            abertoPeloMouse = true;
        });

        menuPerfil.addEventListener("pointerleave", () => {
            if (!abertoPeloMouse) return;
            menuPerfil.open = false;
            abertoPeloMouse = false;
        });

        menuPerfil.querySelector("summary").addEventListener("click", (evento) => {
            if (!abertoPeloMouse) return;
            evento.preventDefault();
            abertoPeloMouse = false;
        });

        menuPerfil.addEventListener("toggle", () => {
            if (!menuPerfil.open) abertoPeloMouse = false;
        });
    }

    // O servidor só inclui o aviso na página quando há um resultado de cadastro a exibir.
    document.querySelector("#aviso-cadastro")?.showModal();

    // showModal() prende o foco no menu, fecha com Esc e bloqueia o fundo.
    const botaoMenu = document.querySelector("#botao-menu");
    const menuLateral = document.querySelector("#menu-lateral");
    if (botaoMenu && menuLateral) {
        botaoMenu.addEventListener("click", () => {
            menuLateral.showModal();
            botaoMenu.setAttribute("aria-expanded", "true");
        });

        // O fundo escuro faz parte do dialog: o clique nele tem o próprio dialog como alvo.
        menuLateral.addEventListener("click", (evento) => {
            const { left, right } = menuLateral.getBoundingClientRect();
            const foraDoMenu = evento.clientX < left || evento.clientX > right;
            if (evento.target === menuLateral && foraDoMenu) menuLateral.close();
        });

        menuLateral.querySelector("#menu-lateral-fechar").addEventListener("click", () => {
            menuLateral.close();
        });

        // Dispara em qualquer fechamento, inclusive por Esc.
        menuLateral.addEventListener("close", () => {
            botaoMenu.setAttribute("aria-expanded", "false");
        });

        // Evita reencontrar o menu aberto ao usar o botão Voltar do navegador.
        window.addEventListener("pagehide", () => menuLateral.close());
    }
});
