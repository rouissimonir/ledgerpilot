package dev.mounir.ledgerpilot.outbox;

import java.time.format.DateTimeFormatter;
import java.util.List;
import java.util.UUID;

import dev.mounir.ledgerpilot.ledger.JsonText;
import dev.mounir.ledgerpilot.ledger.PostTransactionCommand;
import dev.mounir.ledgerpilot.ledger.PostingLine;

/**
 * Envelope for {@code ledger.transactions.posted}. Ids, codes, sides, and minor units only.
 * The description is not part of the event.
 */
public final class TransactionPostedEvent {

    private TransactionPostedEvent() {
    }

    public static String json(UUID eventId, UUID transactionId, PostTransactionCommand command) {
        StringBuilder json = new StringBuilder();
        json.append("{\"eventId\":").append(JsonText.quote(eventId.toString()));
        json.append(",\"type\":").append(JsonText.quote(OutboxTopics.TRANSACTION_POSTED_TYPE));
        json.append(",\"occurredAt\":")
                .append(JsonText.quote(DateTimeFormatter.ISO_INSTANT.format(command.occurredAt())));
        json.append(",\"aggregateId\":").append(JsonText.quote(transactionId.toString()));
        json.append(",\"payload\":{\"transactionId\":").append(JsonText.quote(transactionId.toString()));
        json.append(",\"externalRef\":");
        if (command.externalRef() == null) {
            json.append("null");
        } else {
            json.append(JsonText.quote(command.externalRef()));
        }
        json.append(",\"postings\":[");
        List<PostingLine> postings = command.postings();
        for (int i = 0; i < postings.size(); i++) {
            if (i > 0) {
                json.append(',');
            }
            PostingLine line = postings.get(i);
            json.append("{\"accountCode\":").append(JsonText.quote(line.accountCode()));
            json.append(",\"side\":").append(JsonText.quote(line.side().name()));
            json.append(",\"amountMinor\":").append(line.amountMinor());
            json.append(",\"currency\":").append(JsonText.quote(line.currency()));
            json.append('}');
        }
        json.append("]}}");
        return json.toString();
    }
}
