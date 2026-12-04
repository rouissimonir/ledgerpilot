package dev.mounir.ledgerpilot.ledger;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/**
 * Read model for one stored journal. It carries ids, codes, sides, and minor units only.
 * The description column is never selected into it.
 */
public record TransactionView(
        UUID transactionId,
        String externalRef,
        Instant occurredAt,
        UUID correctsFindingId,
        List<PostingView> postings) {

    public record PostingView(String accountCode, Side side, long amountMinor, String currency) {
    }
}
