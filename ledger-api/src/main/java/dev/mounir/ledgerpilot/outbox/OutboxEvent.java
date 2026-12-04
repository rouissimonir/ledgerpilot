package dev.mounir.ledgerpilot.outbox;

import java.util.UUID;

public record OutboxEvent(UUID id, String topic, String aggregateId, String payload) {
}
