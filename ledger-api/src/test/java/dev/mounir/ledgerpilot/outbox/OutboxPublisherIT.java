package dev.mounir.ledgerpilot.outbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;

import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.test.annotation.DirtiesContext;
import org.springframework.jdbc.core.JdbcTemplate;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;
import org.testcontainers.kafka.KafkaContainer;

// @Testcontainers is declared first so its afterAll runs last: the Spring context (and the
// poller) closes before the containers stop.
@Testcontainers
@SpringBootTest(
        webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = {
                "ledgerpilot.outbox.publisher.enabled=true",
                "ledgerpilot.outbox.publisher.interval-ms=200"
        })
@DirtiesContext
class OutboxPublisherIT {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:16");

    @Container
    @ServiceConnection
    static KafkaContainer kafka = new KafkaContainer("apache/kafka:4.4.0");

    @Autowired
    private TestRestTemplate rest;

    @Autowired
    private JdbcTemplate jdbc;

    @Autowired
    private ObjectMapper json;

    @BeforeEach
    void resetLedger() {
        jdbc.update("DELETE FROM idempotency_record");
        jdbc.update("DELETE FROM posting");
        jdbc.update("DELETE FROM outbox");
        jdbc.update("DELETE FROM transaction");
        jdbc.update("UPDATE account_balance SET debit_minor = 0, credit_minor = 0");
    }

    @Test
    void postedJournalIsPublishedOnceAndMarked() throws Exception {
        ResponseEntity<String> created = post("inv-2001", invoice("Invoice 2001"));
        assertEquals(HttpStatus.CREATED, created.getStatusCode());
        String transactionId = json.readTree(created.getBody()).get("transactionId").asText();

        // A replay must not add a second event.
        assertEquals(HttpStatus.CREATED, post("inv-2001", invoice("Invoice 2001")).getStatusCode());
        assertEquals(1L, jdbc.queryForObject("SELECT count(*) FROM outbox", Long.class));

        awaitPublished();
        String eventId = jdbc.queryForObject("SELECT id::text FROM outbox", String.class);

        List<ConsumerRecord<String, String>> records = consume(Duration.ofSeconds(20));
        assertEquals(1, records.size());
        ConsumerRecord<String, String> record = records.get(0);
        assertEquals(transactionId, record.key());
        assertFalse(record.value().contains("description"));
        assertFalse(record.value().contains("Invoice 2001"));

        JsonNode event = json.readTree(record.value());
        assertEquals(eventId, event.get("eventId").asText());
        assertEquals("ledger.transaction.posted", event.get("type").asText());
        assertEquals(transactionId, event.get("aggregateId").asText());
        JsonNode payload = event.get("payload");
        assertEquals("INV-2001", payload.get("externalRef").asText());
        assertEquals(2, payload.get("postings").size());
        assertEquals(42000L, payload.get("postings").get(0).get("amountMinor").asLong());
    }

    private void awaitPublished() throws InterruptedException {
        Instant deadline = Instant.now().plusSeconds(30);
        while (Instant.now().isBefore(deadline)) {
            Long published = jdbc.queryForObject(
                    "SELECT count(*) FROM outbox WHERE published_at IS NOT NULL", Long.class);
            if (published != null && published == 1L) {
                return;
            }
            Thread.sleep(200);
        }
        throw new AssertionError("outbox row was not published");
    }

    private List<ConsumerRecord<String, String>> consume(Duration window) {
        Map<String, Object> config = Map.of(
                ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, kafka.getBootstrapServers(),
                ConsumerConfig.GROUP_ID_CONFIG, "outbox-it-" + UUID.randomUUID(),
                ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest",
                ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class,
                ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class);
        List<ConsumerRecord<String, String>> records = new ArrayList<>();
        try (KafkaConsumer<String, String> consumer = new KafkaConsumer<>(config)) {
            consumer.subscribe(List.of(OutboxTopics.TRANSACTIONS_POSTED));
            Instant deadline = Instant.now().plus(window);
            while (Instant.now().isBefore(deadline) && records.isEmpty()) {
                consumer.poll(Duration.ofMillis(500)).forEach(records::add);
            }
            // Give a duplicate a moment to show up before asserting exactly one.
            consumer.poll(Duration.ofSeconds(2)).forEach(records::add);
        }
        assertNotNull(records);
        return records;
    }

    private ResponseEntity<String> post(String key, String body) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.set("Idempotency-Key", key);
        return rest.postForEntity("/transactions", new HttpEntity<>(body, headers), String.class);
    }

    private static String invoice(String description) {
        return """
                {
                  "externalRef": "INV-2001",
                  "description": "%s",
                  "occurredAt": "2026-11-28T15:00:00Z",
                  "postings": [
                    { "accountCode": "1100", "side": "DEBIT", "amountMinor": 42000, "currency": "USD" },
                    { "accountCode": "4000", "side": "CREDIT", "amountMinor": 42000, "currency": "USD" }
                  ]
                }
                """.formatted(description);
    }
}
