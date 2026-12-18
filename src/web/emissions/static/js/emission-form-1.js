/**
 * Formulário de emissão suspeita: o que só a emissão tem.
 *
 * 1. Município pelo ponto: com latitude e longitude válidas, consulta o
 *    município no Ibama (rota lookup_municipality, a mesma do evento) e o
 *    escolhe na lista. Perto da divisa, o município pode ser de outra UF: ele
 *    entra na lista. O fiscal pode trocar a escolha.
 *
 * Fiscais, entidade, responsáveis, frequências e anexos ficam em
 * common/static/js/record-form-<n>.js, carregado antes deste arquivo.
 */
(function () {
    "use strict";

    const form = document.getElementById("formulario-emissao");
    if (!form || form.classList.contains("form-somente-leitura")) {
        return;
    }

    // --- 1. Município pelo ponto ---
    const municipality = document.getElementById("emissao-municipio");
    const status = document.getElementById("emissao-municipio-status");
    const latitude = document.getElementById("emissao-latitude");
    const longitude = document.getElementById("emissao-longitude");
    /** Consulta em andamento, cancelada quando o ponto muda de novo. */
    let lookup = null;

    /**
     * Escolhe o município na lista, acrescentando-o se for de outra UF.
     * @param {{code: number, name: string, state: string}} found Resposta da consulta.
     */
    function chooseMunicipality(found) {
        const code = String(found.code);
        let option = Array.from(municipality.options).find(function (item) {
            return item.value === code;
        });
        if (!option) {
            option = new Option(found.name + "/" + found.state, code);
            municipality.add(option);
        }
        municipality.value = code;
        status.textContent = "Município identificado pelo ponto: " + found.name + "/" + found.state + ".";
    }

    /** Consulta o município das coordenadas, se as duas forem válidas. */
    function lookupMunicipality() {
        if (lookup) {
            lookup.abort();
        }
        status.textContent = "";
        if (!latitude.value || !longitude.value
            || !latitude.validity.valid || !longitude.validity.valid) {
            return;
        }
        const request = new AbortController();
        lookup = request;
        status.textContent = "Identificando o município…";
        const params = new URLSearchParams({ latitude: latitude.value, longitude: longitude.value });
        fetch(municipality.dataset.consultaUrl + "?" + params, {
            signal: request.signal,
            headers: { Accept: "application/json" },
        })
            .then(function (response) {
                if (!response.ok) {
                    throw new Error(String(response.status));
                }
                // null quando o ponto não tem um município único.
                return response.json();
            })
            .then(function (found) {
                if (found) {
                    chooseMunicipality(found);
                } else {
                    status.textContent = "Nenhum município identificado nesse ponto. Escolha na lista.";
                }
            })
            .catch(function (error) {
                if (error.name !== "AbortError") {
                    status.textContent = "Não foi possível consultar o município. Escolha na lista.";
                }
            });
    }

    // O mapa dispara um change só, na longitude, depois de preencher os dois campos.
    latitude.addEventListener("change", lookupMunicipality);
    longitude.addEventListener("change", lookupMunicipality);
    municipality.addEventListener("change", function () {
        status.textContent = "";
    });
})();
