from app_base.core.errors import ConflictError, DiddiShopError, ValidationError


class WithdrawalBelowMinimum(ValidationError):
    code = "WITHDRAWAL_BELOW_MINIMUM"


class WithdrawalFeeExceedsAmount(ValidationError):
    code = "WITHDRAWAL_FEE_EXCEEDS_AMOUNT"


class WithdrawalFeeUnavailable(DiddiShopError):
    """DiddiPay could not tell the fee, so no amount can be promised to the seller."""

    code = "WITHDRAWAL_FEE_UNAVAILABLE"
    status_code = 502


class WithdrawalFeeChanged(ConflictError):
    """The fee DiddiPay charges is not the one the seller was shown: nothing was reserved."""

    code = "WITHDRAWAL_FEE_CHANGED"


class InvalidBeneficiary(ValidationError):
    code = "INVALID_BENEFICIARY"


class InsufficientWalletBalance(ConflictError):
    code = "INSUFFICIENT_WALLET_BALANCE"


class BeneficiaryNotConfigured(ConflictError):
    code = "PAYOUT_BENEFICIARY_NOT_CONFIGURED"


class WithdrawalBlockedByClaim(ConflictError):
    code = "WITHDRAWAL_BLOCKED_BY_CLAIM"


class WithdrawalQuoteExpired(ConflictError):
    code = "WITHDRAWAL_QUOTE_EXPIRED"


class WithdrawalQuoteMismatch(ConflictError):
    code = "WITHDRAWAL_QUOTE_MISMATCH"


class IdempotencyKeyReused(ConflictError):
    code = "IDEMPOTENCY_CONFLICT"


class WithdrawalNotFound(DiddiShopError):
    code = "WITHDRAWAL_NOT_FOUND"
    status_code = 404


class PayoutCallbackInvalid(ValidationError):
    code = "INVALID_PAYOUT_EVENT"


class PayoutCallbackMismatch(ConflictError):
    code = "PAYOUT_CALLBACK_MISMATCH"


class WithdrawalNotReady(DiddiShopError):
    """The callback is for a withdrawal Shop does not know (yet): ask DiddiPay to retry."""

    code = "WITHDRAWAL_NOT_READY"
    status_code = 503
