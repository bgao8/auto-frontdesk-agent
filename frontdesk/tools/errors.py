class ToolInputError(Exception):
    """The arguments are malformed (missing, wrong type, extra keys) -> error_kind 'invalid_input'."""


class ToolRejected(Exception):
    """The arguments are fine, but a business rule says no -> error_kind 'rejected'."""
