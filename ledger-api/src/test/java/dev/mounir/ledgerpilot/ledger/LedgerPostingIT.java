package dev.mounir.ledgerpilot.ledger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;

import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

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
import org.springframework.jdbc.core.JdbcTemplate;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

@SpringBootTest(
        webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "ledgerpilot.outbox.publisher.enabled=false")
@Testcontainers
class LedgerPostingIT {

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:16");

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
    void postsBalancedInvoiceAndReplaysTheSameBody() throws Exception {
        ResponseEntity<String> created = post("inv-1042", invoice("Invoice 1042", 150000));
        assertEquals(HttpStatus.CREATED, created.getStatusCode());
        assertPostedInvoice(created.getBody());
        assertInvoiceWritten();
        assertOutboxEvent(created.getBody());
        assertEquals("Invoice 1042", storedDescription("inv-1042"));
        assertBalance("1100", 150000, 0);
        assertBalance("4000", 0, 150000);
        assertBalance("1000", 0, 0);

        ResponseEntity<String> replay = post("inv-1042", invoice("Invoice 1042", 150000));
        assertEquals(HttpStatus.CREATED, replay.getStatusCode());
        assertEquals(created.getBody(), replay.getBody());
        assertInvoiceWritten();
        assertBalance("1100", 150000, 0);
        assertBalance("4000", 0, 150000);
        assertBalance("1000", 0, 0);
    }

    @Test
    void unbalancedPostWritesNothingThenSameKeyCanPost() throws Exception {
        String key = "inv-1042-unbalanced";
        ResponseEntity<String> rejected = post(key, invoice("Invoice 1042", 140000));
        assertEquals(HttpStatus.UNPROCESSABLE_ENTITY, rejected.getStatusCode());
        assertEquals("UNBALANCED", read(rejected.getBody()).get("code").asText());
        assertNothingWritten();
        assertBalance("1100", 0, 0);
        assertBalance("4000", 0, 0);
        assertBalance("1000", 0, 0);

        ResponseEntity<String> created = post(key, invoice("Invoice 1042", 150000));
        assertEquals(HttpStatus.CREATED, created.getStatusCode());
        assertPostedInvoice(created.getBody());
        assertInvoiceWritten();
        assertEquals("Invoice 1042", storedDescription(key));
        assertBalance("1100", 150000, 0);
        assertBalance("4000", 0, 150000);
        assertBalance("1000", 0, 0);
    }

    @Test
    void sameKeyWithDifferentDescriptionConflicts() throws Exception {
        String key = "inv-1042-conflict";
        ResponseEntity<String> created = post(key, invoice("Invoice 1042", 150000));
        assertEquals(HttpStatus.CREATED, created.getStatusCode());
        String originalBody = created.getBody();
        assertInvoiceWritten();
        assertBalance("1100", 150000, 0);
        assertBalance("4000", 0, 150000);
        assertBalance("1000", 0, 0);

        ResponseEntity<String> conflict = post(key, invoice("Invoice 1042 revised", 150000));
        assertEquals(HttpStatus.CONFLICT, conflict.getStatusCode());
        assertEquals("IDEMPOTENCY_CONFLICT", read(conflict.getBody()).get("code").asText());
        assertEquals(originalBody, post(key, invoice("Invoice 1042", 150000)).getBody());
        assertEquals("Invoice 1042", storedDescription(key));
        assertInvoiceWritten();
        assertBalance("1100", 150000, 0);
        assertBalance("4000", 0, 150000);
        assertBalance("1000", 0, 0);
    }

    private void assertPostedInvoice(String body) throws Exception {
        assertNotNull(body);
        assertFalse(body.contains("description"));
        assertFalse(body.contains("Invoice 1042"));
        JsonNode root = read(body);
        assertFalse(root.has("description"));
        assertEquals("INV-1042", root.get("externalRef").asText());
        assertEquals("2026-11-24T08:00:00Z", root.get("occurredAt").asText());
        UUID.fromString(root.get("transactionId").asText());
        JsonNode postings = root.get("postings");
        assertEquals(2, postings.size());
        JsonNode debit = posting(postings, "1100");
        assertEquals("DEBIT", debit.get("side").asText());
        assertEquals(150000L, debit.get("amountMinor").asLong());
        assertEquals("USD", debit.get("currency").asText());
        assertFalse(debit.has("description"));
        JsonNode credit = posting(postings, "4000");
        assertEquals("CREDIT", credit.get("side").asText());
        assertEquals(150000L, credit.get("amountMinor").asLong());
        assertEquals("USD", credit.get("currency").asText());
        assertFalse(credit.has("description"));
    }

    private static JsonNode posting(JsonNode postings, String accountCode) {
        for (JsonNode posting : postings) {
            if (accountCode.equals(posting.get("accountCode").asText())) {
                return posting;
            }
        }
        throw new AssertionError("missing posting " + accountCode);
    }

    private void assertInvoiceWritten() {
        assertEquals(1L, count("transaction"));
        assertEquals(2L, count("posting"));
        assertEquals(1L, count("idempotency_record"));
        assertEquals(1L, count("outbox"));
    }

    private void assertOutboxEvent(String postBody) throws Exception {
        String transactionId = read(postBody).get("transactionId").asText();
        assertEquals("ledger.transactions.posted",
                jdbc.queryForObject("SELECT topic FROM outbox", String.class));
        assertEquals(transactionId,
                jdbc.queryForObject("SELECT aggregate_id FROM outbox", String.class));
        assertEquals(0L, jdbc.queryForObject(
                "SELECT count(*) FROM outbox WHERE published_at IS NOT NULL", Long.class));
        String payload = jdbc.queryForObject("SELECT payload::text FROM outbox", String.class);
        assertFalse(payload.contains("description"));
        assertFalse(payload.contains("Invoice 1042"));
        JsonNode event = read(payload);
        assertEquals(jdbc.queryForObject("SELECT id::text FROM outbox", String.class),
                event.get("eventId").asText());
        assertEquals("ledger.transaction.posted", event.get("type").asText());
        assertEquals(transactionId, event.get("aggregateId").asText());
        assertEquals("2026-11-24T08:00:00Z", event.get("occurredAt").asText());
        assertEquals(transactionId, event.get("payload").get("transactionId").asText());
        assertEquals("INV-1042", event.get("payload").get("externalRef").asText());
        assertEquals(2, event.get("payload").get("postings").size());
    }

    private void assertNothingWritten() {
        assertEquals(0L, count("transaction"));
        assertEquals(0L, count("posting"));
        assertEquals(0L, count("idempotency_record"));
        assertEquals(0L, count("outbox"));
    }

    private void assertBalance(String code, long debitMinor, long creditMinor) throws Exception {
        ResponseEntity<String> response = rest.getForEntity("/accounts/" + code + "/balance", String.class);
        assertEquals(HttpStatus.OK, response.getStatusCode());
        JsonNode body = read(response.getBody());
        assertEquals(code, body.get("accountCode").asText());
        assertEquals(debitMinor, body.get("debitMinor").asLong());
        assertEquals(creditMinor, body.get("creditMinor").asLong());
    }

    private String storedDescription(String key) {
        return jdbc.queryForObject(
                "SELECT description FROM transaction WHERE idempotency_key = ?",
                String.class,
                key);
    }

    private long count(String table) {
        Long count = jdbc.queryForObject("SELECT count(*) FROM " + table, Long.class);
        assertNotNull(count);
        return count;
    }

    private ResponseEntity<String> post(String key, String body) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.set("Idempotency-Key", key);
        return rest.postForEntity("/transactions", new HttpEntity<>(body, headers), String.class);
    }

    private JsonNode read(String body) throws Exception {
        assertNotNull(body);
        return json.readTree(body);
    }

    private static String invoice(String description, long creditMinor) {
        return """
                {
                  "externalRef": "INV-1042",
                  "description": "%s",
                  "occurredAt": "2026-11-24T08:00:00Z",
                  "postings": [
                    { "accountCode": "1100", "side": "DEBIT", "amountMinor": 150000, "currency": "USD" },
                    { "accountCode": "4000", "side": "CREDIT", "amountMinor": %d, "currency": "USD" }
                  ]
                }
                """.formatted(description, creditMinor);
    }
}
