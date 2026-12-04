package dev.mounir.ledgerpilot.reconcile;

import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;

import dev.mounir.ledgerpilot.ledger.Side;

/**
 * Everything the scanner reads, in one response. Ids, account codes, sides, minor units,
 * currencies, and dates only: no description, no account names, no idempotency keys.
 */
public record ReconcileSnapshot(
        List<Balance> balances,
        List<Transaction> transactions,
        List<SourceDocument> sourceDocuments) {

    public record Balance(String accountCode, long debitMinor, long creditMinor) {
    }

    public record Transaction(UUID transactionId, String externalRef, Instant occurredAt, List<Posting> postings) {
    }

    public record Posting(String accountCode, Side side, long amountMinor, String currency) {
    }

    public record SourceDocument(
            UUID id,
            String externalRef,
            long expectedAmountMinor,
            String currency,
            String debitAccountCode,
            String creditAccountCode,
            LocalDate issuedOn) {
    }
}
