"""Comprova que a ação enviada no cadastro é a que o usuário consultou.

Ao consultar uma ação, o servidor entrega um comprovante assinado. O cadastro
só aceita o código acompanhado do comprovante correspondente, o que impede
preencher o formulário com os dados de uma ação e salvá-lo com outra.
"""

from itsdangerous import BadData, URLSafeTimedSerializer

from src.config import SESSION_SECRET

_VALIDADE = 4 * 60 * 60  # Segundos.
_assinador = URLSafeTimedSerializer(SESSION_SECRET, salt="comprovante-acao")


def emitir_comprovante(codigo: int, identificador: str, id_fiscal: int | None) -> str:
    """Assina os dados da ação consultada.

    Args:
        codigo (int): Código numérico da ação.
        identificador (str): Código textual retornado pelo eFiscaliza.
        id_fiscal (int | None): Fiscal que consultou, ou None sem identidade.

    Returns:
        str: Comprovante a devolver com o formulário.
    """
    return _assinador.dumps([codigo, identificador, id_fiscal])


def ler_comprovante(comprovante: str, codigo: int, id_fiscal: int | None) -> str | None:
    """Confere se o comprovante pertence à ação e ao fiscal informados.

    Args:
        comprovante (str): Valor recebido do formulário.
        codigo (int): Código numérico que se pretende usar.
        id_fiscal (int | None): Fiscal da sessão, ou None sem identidade.

    Returns:
        str | None: Código textual da ação consultada. None quando o comprovante
            é inválido, expirou ou pertence a outra ação ou a outro fiscal.
    """
    try:
        codigo_consultado, identificador, fiscal = _assinador.loads(comprovante, max_age=_VALIDADE)
    except BadData:
        return None
    return identificador if (codigo_consultado, fiscal) == (codigo, id_fiscal) else None
