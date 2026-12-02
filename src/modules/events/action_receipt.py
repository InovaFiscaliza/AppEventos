"""Comprova que a ação enviada no cadastro é a que o usuário consultou.

Ao consultar uma ação, o servidor entrega um comprovante assinado. O cadastro
só aceita o código acompanhado do comprovante correspondente, o que impede
preencher o formulário com os dados de uma ação e salvá-lo com outra.
"""

from itsdangerous import BadData, URLSafeTimedSerializer

from src.config import SESSION_SECRET


class ActionReceipt:
    """Emite e confere comprovantes assinados de ações consultadas.

    Args:
        None.

    Returns:
        ActionReceipt: Assinador dos comprovantes.
    """

    MAX_AGE = 4 * 60 * 60  # Segundos.
    # O salt continua o mesmo para não invalidar comprovantes já emitidos.
    _signer = URLSafeTimedSerializer(SESSION_SECRET, salt="comprovante-acao")

    def issue(self, code: int, identifier: str, fiscal_id: int | None) -> str:
        """Assina os dados da ação consultada.

        Args:
            code (int): Código numérico da ação.
            identifier (str): Código textual retornado pelo eFiscaliza.
            fiscal_id (int | None): Fiscal que consultou, ou None sem identidade.

        Returns:
            str: Comprovante a devolver com o formulário.
        """
        return self._signer.dumps([code, identifier, fiscal_id])

    def read(self, receipt: str, code: int, fiscal_id: int | None) -> str | None:
        """Confere se o comprovante pertence à ação e ao fiscal informados.

        Args:
            receipt (str): Valor recebido do formulário.
            code (int): Código numérico que se pretende usar.
            fiscal_id (int | None): Fiscal da sessão, ou None sem identidade.

        Returns:
            str | None: Código textual da ação consultada. None quando o comprovante
                é inválido, expirou ou pertence a outra ação ou a outro fiscal.
        """
        try:
            signed_code, identifier, signed_fiscal = self._signer.loads(
                receipt, max_age=self.MAX_AGE
            )
        except BadData:
            return None
        return identifier if (signed_code, signed_fiscal) == (code, fiscal_id) else None
