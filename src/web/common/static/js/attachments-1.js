/**
 * Painel de anexos (common/partials/record_attachments.html), nos formulários de
 * registro e no tratamento do ticket: escolhas somadas, conferidas contra os
 * limites, arrastar e soltar e miniaturas (as dos novos, feitas pelo navegador; as
 * dos gravados, pelo servidor).
 *
 * O formulário leva data-registro com o artigo e o nome do dono dos anexos ("o
 * teste", "a emissão"), usados nas mensagens. Os textos entram por textContent,
 * nunca como HTML.
 */
(function () {
    "use strict";

    // O campo de arquivo troca a seleção a cada escolha; aqui as escolhas se somam
    // em chosenFiles, devolvidas ao campo por um DataTransfer para irem no envio.
    const fileInput = document.getElementById("anexos-arquivos");
    const form = fileInput.form;
    const record = form.dataset.registro;
    const newList = document.getElementById("anexos-novos");
    const savedList = document.getElementById("anexos-gravados");
    const attachmentEmpty = document.getElementById("anexos-vazio");
    const attachmentCounter = document.getElementById("anexos-contagem");
    const attachmentError = document.getElementById("anexos-erro");
    const dropArea = document.getElementById("anexos-area");
    const accepted = fileInput.accept.split(",").filter(function (item) {
        return item.startsWith(".");
    });
    const maxBytes = Number(fileInput.dataset.maxBytes);
    const maxUpload = Number(fileInput.dataset.maxEnvio);
    const maxCount = Number(fileInput.dataset.maxQuantidade);
    const megabyte = 1024 * 1024;
    let chosenFiles = [];
    let canMerge = true;
    try {
        new DataTransfer();
    } catch (error) {
        canMerge = false; // Navegador antigo: vale a última escolha, sem somar.
    }

    /**
     * Escreve um tamanho em bytes como o usuário lê.
     * @param {number} size Tamanho em bytes.
     * @returns {string} Texto como "820 KB" ou "1,5 MB".
     */
    function sizeText(size) {
        if (size < megabyte) {
            return Math.max(1, Math.round(size / 1024)) + " KB";
        }
        return (size / megabyte).toFixed(1).replace(".", ",") + " MB";
    }

    /**
     * Anexos gravados que o registro mantém (sem a caixa Excluir marcada).
     * @returns {number} Quantidade.
     */
    function keptCount() {
        return savedList.querySelectorAll(
            "li[data-anexo] input[type=checkbox]:not(:checked)"
        ).length;
    }

    /**
     * Confere um arquivo novo contra os limites, contando os já aceitos.
     * @param {File} file Arquivo escolhido.
     * @param {File[]} acceptedFiles Arquivos já aceitos nesta conferência.
     * @returns {string} Motivo da recusa, ou vazio.
     */
    function fileError(file, acceptedFiles) {
        const name = file.name.toLowerCase();
        const dot = name.lastIndexOf(".");
        if (dot < 0 || !accepted.includes(name.slice(dot))) {
            return file.name + ": tipo não aceito.";
        }
        if (!file.size) {
            return file.name + ": arquivo vazio.";
        }
        if (file.size > maxBytes) {
            return file.name + ": passa de " + maxBytes / megabyte + " MB.";
        }
        if (keptCount() + acceptedFiles.length >= maxCount) {
            return file.name + ": " + record + " aceita até " + maxCount + " anexos.";
        }
        const total = acceptedFiles.reduce(function (sum, item) {
            return sum + item.size;
        }, file.size);
        if (total > maxUpload) {
            return file.name + ": passa de " + maxUpload / megabyte
                + " MB neste envio. Salve e acrescente o restante na edição.";
        }
        return "";
    }

    // Endereços temporários (blob:) das prévias dos arquivos escolhidos; liberados
    // a cada redesenho, para não prender a memória das fotos e vídeos.
    let previewUrls = [];

    /**
     * Extensão do arquivo em maiúsculas, mostrada no lugar da miniatura.
     * @param {string} name Nome do arquivo.
     * @returns {string} Texto como "PDF", ou vazio sem extensão.
     */
    function extensionText(name) {
        const dot = name.lastIndexOf(".");
        return dot < 0 ? "" : name.slice(dot + 1).toUpperCase();
    }

    /**
     * Troca uma miniatura que não abriu pela extensão do arquivo.
     * @param {HTMLImageElement|HTMLVideoElement} media Imagem ou vídeo da miniatura.
     */
    function showExtension(media) {
        const box = media.closest(".anexo-miniatura");
        if (box) {
            box.textContent = media.dataset.extensao || "";
        }
    }

    /**
     * Miniatura de um arquivo escolhido: a própria imagem, o primeiro quadro do
     * vídeo ou, nos demais tipos (e no HEIC que o navegador não abre), a extensão.
     * @param {File} file Arquivo escolhido.
     * @returns {HTMLSpanElement} Caixa da miniatura.
     */
    function previewBox(file) {
        const box = document.createElement("span");
        box.className = "anexo-miniatura";
        box.setAttribute("aria-hidden", "true");
        const extension = extensionText(file.name);
        const kind = file.type.split("/")[0] || (/^(HEIC|HEIF)$/.test(extension) ? "image" : "");
        if (kind !== "image" && kind !== "video") {
            box.textContent = extension;
            return box;
        }
        const url = URL.createObjectURL(file);
        previewUrls.push(url);
        const media = document.createElement(kind === "image" ? "img" : "video");
        media.dataset.extensao = extension;
        media.addEventListener("error", function () { showExtension(media); });
        if (kind === "image") {
            media.alt = "";
            media.src = url;
        } else {
            // Só os metadados e o quadro de 0,1 s: o vídeo não toca.
            media.muted = true;
            media.preload = "metadata";
            media.src = url + "#t=0.1";
        }
        box.append(media);
        return box;
    }

    /** Devolve chosenFiles ao campo e redesenha a lista e o contador. */
    function refreshAttachments() {
        if (canMerge) {
            const transfer = new DataTransfer();
            chosenFiles.forEach(function (file) {
                transfer.items.add(file);
            });
            fileInput.files = transfer.files;
        }
        newList.replaceChildren();
        previewUrls.forEach(URL.revokeObjectURL);
        previewUrls = [];
        chosenFiles.forEach(function (file, index) {
            const item = document.createElement("li");
            item.dataset.indice = String(index);
            const name = document.createElement("span");
            name.className = "anexo-nome";
            name.textContent = file.name;
            const size = document.createElement("span");
            size.className = "teste-anexo-dados";
            size.textContent = sizeText(file.size);
            item.append(previewBox(file), name, size);
            if (canMerge) {
                item.append(removeButton("Retirar " + file.name));
            }
            newList.append(item);
        });
        const total = keptCount() + chosenFiles.length;
        attachmentCounter.textContent = total + (total === 1 ? " anexo" : " anexos");
        attachmentEmpty.hidden = total > 0
            || savedList.querySelector("li[data-anexo]") !== null;
    }

    /**
     * Soma arquivos escolhidos ou arrastados aos já escolhidos, conferindo cada um.
     * @param {FileList} files Arquivos novos.
     */
    function addFiles(files) {
        const picked = Array.from(files);
        const base = canMerge ? chosenFiles.slice() : [];
        const errors = [];
        picked.forEach(function (file) {
            const error = fileError(file, base);
            if (error) {
                errors.push(error);
            } else {
                base.push(file);
            }
        });
        // Sem DataTransfer não há como tirar só o arquivo recusado do campo.
        chosenFiles = !canMerge && errors.length ? [] : base;
        if (!canMerge && errors.length) {
            fileInput.value = "";
        }
        attachmentError.textContent = errors.join(" ");
        refreshAttachments();
    }

    fileInput.addEventListener("change", function () {
        addFiles(fileInput.files);
    });

    /**
     * Diz se o que está sendo arrastado traz arquivos (e não, por exemplo, texto).
     * @param {DragEvent} event Evento de arrastar.
     * @returns {boolean} Verdadeiro com arquivos.
     */
    function hasFiles(event) {
        return Array.from(event.dataTransfer.types).includes("Files");
    }

    // Arrastar só faz sentido se os arquivos puderem ser devolvidos ao campo.
    if (canMerge && !form.classList.contains("form-somente-leitura")) {
        dropArea.querySelector(".teste-anexos-dica").hidden = false;
        ["dragenter", "dragover"].forEach(function (type) {
            dropArea.addEventListener(type, function (event) {
                if (hasFiles(event)) {
                    event.preventDefault();
                    event.dataTransfer.dropEffect = "copy";
                    dropArea.classList.add("teste-anexos-area-ativa");
                }
            });
        });
        dropArea.addEventListener("dragleave", function (event) {
            if (!dropArea.contains(event.relatedTarget)) {
                dropArea.classList.remove("teste-anexos-area-ativa");
            }
        });
        dropArea.addEventListener("drop", function (event) {
            event.preventDefault();
            dropArea.classList.remove("teste-anexos-area-ativa");
            addFiles(event.dataTransfer.files);
        });
        // Um arquivo solto fora da área abriria no navegador e perderia o formulário.
        ["dragover", "drop"].forEach(function (type) {
            window.addEventListener(type, function (event) {
                if (hasFiles(event) && !dropArea.contains(event.target)) {
                    event.preventDefault();
                    event.dataTransfer.dropEffect = "none";
                }
            });
        });
    }

    newList.addEventListener("click", function (event) {
        const button = event.target.closest(".teste-remover");
        if (!button) {
            return;
        }
        chosenFiles.splice(Number(button.closest("li").dataset.indice), 1);
        attachmentError.textContent = "";
        refreshAttachments();
    });

    savedList.addEventListener("change", refreshAttachments);
    // Miniatura gravada que o servidor não conseguiu gerar: fica a extensão. O
    // erro de imagem não sobe na árvore, por isso a captura; as que falharam
    // antes deste script já estão completas, sem largura.
    savedList.addEventListener("error", function (event) {
        if (event.target.matches(".anexo-miniatura > img")) {
            showExtension(event.target);
        }
    }, true);
    savedList.querySelectorAll(".anexo-miniatura > img").forEach(function (image) {
        if (image.complete && !image.naturalWidth) {
            showExtension(image);
        }
    });
    refreshAttachments();

    /**
     * Cria o botão que retira um arquivo escolhido; a ação fica na delegação da lista.
     * @param {string} label Descrição lida pelo leitor de tela.
     * @returns {HTMLButtonElement} Botão de remover.
     */
    function removeButton(label) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "botao-linha icone-remover teste-remover";
        button.setAttribute("aria-label", label);
        button.title = label;
        return button;
    }
})();
