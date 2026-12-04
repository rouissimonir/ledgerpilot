package dev.mounir.ledgerpilot.outbox;

import java.util.List;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Polls the outbox and publishes each row to Kafka, keyed by the aggregate id. At-least-once:
 * a row is marked published only after the broker acknowledged it, so a crash between the two
 * sends that event again. Consumers dedupe on {@code eventId}.
 */
@Component
@ConditionalOnProperty(name = "ledgerpilot.outbox.publisher.enabled", havingValue = "true", matchIfMissing = true)
public class OutboxPublisher {

    private static final Logger log = LoggerFactory.getLogger(OutboxPublisher.class);

    private final OutboxRepository outbox;
    private final KafkaTemplate<String, String> kafka;
    private final TransactionTemplate transaction;
    private final int batchSize;

    public OutboxPublisher(
            OutboxRepository outbox,
            KafkaTemplate<String, String> kafka,
            PlatformTransactionManager transactionManager,
            @Value("${ledgerpilot.outbox.publisher.batch-size:100}") int batchSize) {
        this.outbox = outbox;
        this.kafka = kafka;
        this.transaction = new TransactionTemplate(transactionManager);
        this.batchSize = batchSize;
    }

    @Scheduled(fixedDelayString = "${ledgerpilot.outbox.publisher.interval-ms:1000}")
    public void poll() {
        try {
            int published = publishBatch();
            if (published > 0) {
                log.info("outbox published count={}", published);
            }
        } catch (RuntimeException ex) {
            // Rows stay unpublished and the next tick retries them. No payload in the log line.
            log.warn("outbox publish failed, will retry: {}", ex.getClass().getSimpleName());
        }
    }

    /** One database transaction per batch: the row locks are held until every send in it is acknowledged. */
    public int publishBatch() {
        Integer published = transaction.execute(status -> {
            List<OutboxEvent> events = outbox.lockUnpublished(batchSize);
            for (OutboxEvent event : events) {
                send(event);
                outbox.markPublished(event.id());
            }
            return events.size();
        });
        return published == null ? 0 : published;
    }

    private void send(OutboxEvent event) {
        try {
            kafka.send(event.topic(), event.aggregateId(), event.payload()).get(10, TimeUnit.SECONDS);
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            throw new OutboxPublishException(event, ex);
        } catch (ExecutionException | TimeoutException ex) {
            throw new OutboxPublishException(event, ex);
        }
    }

    static class OutboxPublishException extends RuntimeException {

        OutboxPublishException(OutboxEvent event, Throwable cause) {
            super("could not publish outbox event " + event.id(), cause);
        }
    }
}
