package dev.mounir.ledgerpilot.finding;

import java.time.Instant;
import java.util.List;
import java.util.UUID;

/**
 * A finding as the correction path sees it. There is no rationale field on purpose: the
 * repair is built from the type, account codes, amount, and currency, never from model text.
 */
public record FindingRow(
        UUID id,
        UUID runId,
        FindingType type,
        FindingStatus status,
        List<String> accountCodes,
        long amountMinor,
        String currency,
        String evidenceJson,
        String decisionActor,
        Instant decidedAt,
        UUID correctionTransactionId) {
}
