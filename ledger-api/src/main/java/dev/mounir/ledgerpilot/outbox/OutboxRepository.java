package dev.mounir.ledgerpilot.outbox;

import java.util.List;
import java.util.UUID;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

@Repository
public class OutboxRepository {

    private final JdbcTemplate jdbc;

    public OutboxRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /** Written inside the posting transaction, so the event commits or rolls back with the journal. */
    @Transactional(propagation = Propagation.MANDATORY)
    public void insert(UUID eventId, String topic, String aggregateId, String payloadJson) {
        jdbc.update("""
                INSERT INTO outbox (id, topic, aggregate_id, payload)
                VALUES (?, ?, ?, ?::jsonb)
                """,
                eventId,
                topic,
                aggregateId,
                payloadJson);
    }

    /**
     * Oldest unpublished rows first. {@code SKIP LOCKED} lets a second poller take the next batch
     * instead of waiting on this one.
     */
    @Transactional(propagation = Propagation.MANDATORY)
    public List<OutboxEvent> lockUnpublished(int limit) {
        return jdbc.query("""
                SELECT id, topic, aggregate_id, payload::text AS payload
                FROM outbox
                WHERE published_at IS NULL
                ORDER BY created_at, id
                LIMIT ?
                FOR UPDATE SKIP LOCKED
                """,
                (rs, row) -> new OutboxEvent(
                        rs.getObject("id", UUID.class),
                        rs.getString("topic"),
                        rs.getString("aggregate_id"),
                        rs.getString("payload")),
                limit);
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void markPublished(UUID id) {
        jdbc.update("UPDATE outbox SET published_at = now() WHERE id = ? AND published_at IS NULL", id);
    }
}
