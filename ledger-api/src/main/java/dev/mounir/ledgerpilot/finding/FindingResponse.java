package dev.mounir.ledgerpilot.finding;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** What a client may read about a finding. No rationale and no evidence figures. */
public record FindingResponse(
        UUID findingId,
        UUID runId,
        FindingType type,
        FindingStatus status,
        List<String> accountCodes,
        long amountMinor,
        String currency,
        String actor,
        Instant decidedAt,
        UUID correctionTransactionId) {

    static FindingResponse of(FindingRow row) {
        return new FindingResponse(row.id(), row.runId(), row.type(), row.status(), row.accountCodes(),
                row.amountMinor(), row.currency(), row.decisionActor(), row.decidedAt(),
                row.correctionTransactionId());
    }
}
