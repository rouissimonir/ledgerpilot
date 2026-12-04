package dev.mounir.ledgerpilot.finding;

import java.time.Instant;
import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.UUID;

import dev.mounir.ledgerpilot.ledger.JsonText;
import dev.mounir.ledgerpilot.outbox.OutboxTopics;

/**
 * Envelopes for the two reconciliation topics. Ids, codes, and minor units only: the rationale
 * is free text and stays in Postgres.
 */
final class FindingEvents {

    private FindingEvents() {
    }

    static String proposed(UUID eventId, Instant at, UUID findingId, UUID runId, FindingType type,
                           List<String> accountCodes, long amountMinor, String currency, List<String> evidenceIds) {
        StringBuilder payload = new StringBuilder();
        payload.append("{\"findingId\":").append(JsonText.quote(findingId.toString()));
        payload.append(",\"runId\":").append(JsonText.quote(runId.toString()));
        payload.append(",\"findingType\":").append(JsonText.quote(type.name()));
        payload.append(",\"accountCodes\":").append(array(accountCodes));
        payload.append(",\"amountMinor\":").append(amountMinor);
        payload.append(",\"currency\":").append(JsonText.quote(currency));
        payload.append(",\"evidenceIds\":").append(array(evidenceIds));
        payload.append('}');
        return envelope(eventId, OutboxTopics.RECONCILIATION_PROPOSED, at, findingId, payload.toString());
    }

    static String decided(UUID eventId, Instant at, UUID findingId, FindingStatus decision, String actor) {
        String payload = "{\"findingId\":" + JsonText.quote(findingId.toString())
                + ",\"decision\":" + JsonText.quote(decision.name())
                + ",\"actor\":" + JsonText.quote(actor)
                + ",\"correctionTransactionId\":null}";
        return envelope(eventId, OutboxTopics.RECONCILIATION_DECIDED, at, findingId, payload);
    }

    private static String envelope(UUID eventId, String type, Instant at, UUID aggregateId, String payload) {
        return "{\"eventId\":" + JsonText.quote(eventId.toString())
                + ",\"type\":" + JsonText.quote(type)
                + ",\"occurredAt\":" + JsonText.quote(DateTimeFormatter.ISO_INSTANT.format(at))
                + ",\"aggregateId\":" + JsonText.quote(aggregateId.toString())
                + ",\"payload\":" + payload + "}";
    }

    private static String array(List<String> values) {
        StringBuilder json = new StringBuilder("[");
        for (int i = 0; i < values.size(); i++) {
            if (i > 0) {
                json.append(',');
            }
            json.append(JsonText.quote(values.get(i)));
        }
        return json.append(']').toString();
    }
}
