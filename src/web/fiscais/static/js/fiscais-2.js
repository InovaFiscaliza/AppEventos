/*
 * Diretório de fiscais: preenche o diálogo de perfis com os dados da linha.
 *
 * O botão de cada linha traz data-acao (endereço que grava os perfis do
 * fiscal), data-nome, data-perfis (chaves separadas por espaço) e, na linha do
 * próprio usuário, data-proprio, que mostra o aviso. Este arquivo copia esses dados para o diálogo #fiscal-perfis; o app-<n>.js o abre pelo
 * data-abre-dialogo do mesmo botão.
 */
(function () {
    "use strict";

    const dialog = document.getElementById("fiscal-perfis");
    if (!dialog) return;

    const form = dialog.querySelector("form");
    const fiscalName = dialog.querySelector("#fiscal-perfis-nome");
    const ownNotice = dialog.querySelector("#fiscal-perfis-proprio");
    const roles = dialog.querySelectorAll('input[name="roles"]');

    for (const button of document.querySelectorAll("[data-acao]")) {
        button.addEventListener("click", () => {
            const active = new Set((button.dataset.perfis || "").split(" "));
            form.action = button.dataset.acao;
            fiscalName.textContent = button.dataset.nome;
            ownNotice.hidden = !("proprio" in button.dataset);
            for (const role of roles) role.checked = active.has(role.value);
        });
    }
})();
