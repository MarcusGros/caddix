from typing import Any


class CaddixError(Exception):
    """Wrap a psycopg execution error; ``orig`` retains the original exception.

    The message uses the server's primary diagnostic when available, otherwise
    the original error text. With ``verbose=True``, it includes the statement,
    parameters and original error instead; these may contain sensitive data.

    :param orig: Original psycopg exception.
    :param stm: Executed statement, or None.
    :param params: Parameters supplied to the failing operation.
    :param verbose: Include statement and parameters in the message.
    """

    def __init__(self, orig: Exception, stm: str | None, params: Any, verbose: bool = False):
        self.orig = orig
        if verbose:
            msg = [
                stm or '', str(params),
                f'{orig.__class__.__name__}: {orig}'
            ]
        else:
            diag = getattr(orig, 'diag', None)
            primary_msg = getattr(diag, 'message_primary', None) if diag else None
            if primary_msg:
                msg = [f'{orig.__class__.__name__}: {primary_msg}']
            elif str(orig):
                msg = [f'{orig.__class__.__name__}: {orig}']
            else:
                msg = [f'{orig.__class__.__name__}']
        super().__init__('\n'.join(msg))


class CaddixSessionError(Exception):
    """Report an invalid session configuration or API argument."""

    pass
