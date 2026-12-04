package dev.mounir.ledgerpilot.ledger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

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
class TransactionLookupIT {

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
    void returnsThePostedJournalWithoutTheDescription() throws Exception {
        ResponseEntity<String> created = post("inv-1042-lookup", """
                {
                  "externalRef": "INV-1042",
                  "description": "Invoice 1042",
                  "occurredAt": "2026-11-24T08:00:00Z",
                  "postings": [
                    { "accountCode": "4000", "side": "CREDIT", "amountMinor": 150000, "currency": "USD" },
                    { "accountCode": "1100", "side": "DEBIT", "amountMinor": 150000, "currency": "USD" }
                  ]
                }
                """);
        assertEquals(HttpStatus.CREATED, created.getStatusCode());
        String id = read(created.getBody()).get("transactionId").asText();

        ResponseEntity<String> found = rest.getForEntity("/transactions/" + id, String.class);
        assertEquals(HttpStatus.OK, found.getStatusCode());
        String body = found.getBody();
        assertNotNull(body);
        assertFalse(body.contains("description"));
        assertFalse(body.contains("Invoice 1042"));

        JsonNode root = read(body);
        assertEquals(id, root.get("transactionId").asText());
        assertEquals("INV-1042", root.get("externalRef").asText());
        assertEquals("2026-11-24T08:00:00Z", root.get("occurredAt").asText());
        assertTrue(root.get("correctsFindingId").isNull());

        JsonNode postings = root.get("postings");
        assertEquals(2, postings.size());
        assertEquals("1100", postings.get(0).get("accountCode").asText());
        assertEquals("DEBIT", postings.get(0).get("side").asText());
        assertEquals(150000L, postings.get(0).get("amountMinor").asLong());
        assertEquals("USD", postings.get(0).get("currency").asText());
        assertEquals("4000", postings.get(1).get("accountCode").asText());
        assertEquals("CREDIT", postings.get(1).get("side").asText());
        assertEquals(150000L, postings.get(1).get("amountMinor").asLong());
        assertEquals("USD", postings.get(1).get("currency").asText());
    }

    @Test
    void unknownIdIsNotFound() throws Exception {
        ResponseEntity<String> missing = rest.getForEntity(
                "/transactions/00000000-0000-4000-8000-000000000000", String.class);
        assertEquals(HttpStatus.NOT_FOUND, missing.getStatusCode());
        JsonNode body = read(missing.getBody());
        assertEquals("NOT_FOUND", body.get("code").asText());
        assertEquals("transaction not found", body.get("message").asText());
    }

    @Test
    void malformedIdIsBadRequest() throws Exception {
        ResponseEntity<String> malformed = rest.getForEntity("/transactions/not-a-uuid", String.class);
        assertEquals(HttpStatus.BAD_REQUEST, malformed.getStatusCode());
        assertEquals("MALFORMED_REQUEST", read(malformed.getBody()).get("code").asText());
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
}
