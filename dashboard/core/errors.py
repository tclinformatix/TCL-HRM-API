"""
The analytics layer's error vocabulary.

Three exception types, because the view mixin has to turn a failure into a
status code and there are exactly three answers worth distinguishing:

  * `BadParameter` -> 400. The caller sent something the API cannot parse.
  * `ScopeDenied`  -> 403. The caller asked for a company or location outside
    their grant. Deliberately NOT 404: the old dashboard returned 404 for this,
    which tells the caller the id does not exist -- so a 200/404 difference
    across a range of ids enumerates the company table.
  * `ProviderError` -> 500, with a generic message.

Nothing here carries an internal exception string to the client. The old
dashboard returned `{'error': f'An error occurred: {str(e)}'}` from all six
actions, which leaks model names, SQL fragments and file paths to anyone who
can provoke a failure.
"""


class AnalyticsError(Exception):
    """Base for everything the analytics layer raises deliberately."""

    status_code = 500
    # What the client is told. Never interpolate an exception into this.
    default_detail = 'The dashboard could not build this widget.'

    def __init__(self, detail=None, code=None):
        self.detail = detail or self.default_detail
        self.code = code or self.__class__.__name__
        super().__init__(self.detail)

    def as_payload(self):
        return {'error': self.detail, 'code': self.code}


class BadParameter(AnalyticsError):
    """A query parameter is missing, malformed, or out of range."""

    status_code = 400
    default_detail = 'One of the request parameters was not valid.'


class ScopeDenied(AnalyticsError):
    """
    The caller asked for data outside their company/location grant.

    403 rather than 404 on purpose -- see the module docstring.
    """

    status_code = 403
    default_detail = 'You do not have access to the requested company or location.'


class ProviderError(AnalyticsError):
    """A provider failed for a reason the caller cannot act on."""

    status_code = 500
