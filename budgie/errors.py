"""Errors shared by the parts of ``budgie`` that compute a change before it is applied."""


class StalePlanError(RuntimeError):
    """Raised when a computed change is applied to a state other than the one it was computed for.

    Imports and categorization runs decide things by looking at one state. Applying their result to
    a different state would act on facts that may no longer be true, so they refuse instead.
    """
