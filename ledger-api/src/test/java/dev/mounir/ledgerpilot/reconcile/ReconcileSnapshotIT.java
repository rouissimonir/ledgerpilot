package dev.mounir.ledgerpilot.reconcile;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;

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
class ReconcileSnapshotIT {

    private static final Set<String> ALLOWED_KEYS = Set.of(
            "balances", "transactions", "sourceDocuments",
            "accountCode", "debitMinor", "creditMinor",
            "transactionId", "externalRef", "occurredAt", "postings",
            "side", "amountMinor", "currency",
            "id", "expectedAmountMinor", "debitAccountCode", "creditAccountCode", "issuedOn");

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
        jdbc.update("UPDATE finding SET correction_transaction_id = NULL");
        jdbc.update("DELETE FROM idempotency_record");
        jdbc.update("DELETE FROM posting");
        jdbc.update("DELETE FROM outbox");
        jdbc.update("DELETE FROM transaction");
        jdbc.update("DELETE FROM finding");
        jdbc.update("DELETE FROM source_document");
        jdbc.update("UPDATE account_balance SET debit_minor = 0, credit_minor = 0");
    }

    @Test
    void emptyLedgerHasTheChartAndNothingElse() throws Exception {
        JsonNode snapshot = snapshot();
        assertEquals(7, snapshot.get("balances").size());
        assertEquals("1000", snapshot.get("balances").get(0).get("accountCode").asText());
        assertEquals("9999", snapshot.get("balances").get(6).get("accountCode").asText());
        assertEquals(0, snapshot.get("transactions").size());
        assertEquals(0, snapshot.get("sourceDocuments").size());
    }

    @Test
    void returnsStoredBalancesPostingsAndSourcesWithoutFreeText() throws Exception {
        post("snap-1", """
                {
                  "externalRef": "INV-3001",
                  "description": "Invoice 3001 for a named customer",
                  "occurredAt": "2026-12-01T09:00:00Z",
                  "postings": [
                    { "accountCode": "4000", "side": "CREDIT", "amountMinor": 25000, "currency": "USD" },
                    { "accountCode": "1100", "side": "DEBIT", "amountMinor": 25000, "currency": "USD" }
                  ]
                }
                """);
        jdbc.update("""
                INSERT INTO source_document (id, external_ref, expected_amount_minor, currency,
                                             debit_account_code, credit_account_code, issued_on)
                VALUES ('20000000-0000-4000-8000-000000003001', 'INV-3001', 25000, 'USD', '1100', '4000',
                        date '2026-12-01')
                """);
        // The snapshot reports the stored cache, not a recomputed sum. That is what the drift check needs.
        jdbc.update("""
                UPDATE account_balance SET debit_minor = debit_minor + 500
                WHERE account_id = (SELECT id FROM account WHERE code = '1100')
                """);

        ResponseEntity<String> response = rest.getForEntity("/reconcile/snapshot", String.class);
        assertEquals(HttpStatus.OK, response.getStatusCode());
        String body = response.getBody();
        assertNotNull(body);
        assertFalse(body.contains("description"));
        assertFalse(body.contains("named customer"));
        assertFalse(body.contains("snap-1"));
        assertFalse(body.contains("Accounts receivable"));

        JsonNode snapshot = json.readTree(body);
        assertEquals(Set.of("balances", "transactions", "sourceDocuments"), fieldNames(snapshot));
        for (String key : allKeys(snapshot)) {
            assertTrue(ALLOWED_KEYS.contains(key), "unexpected key " + key);
        }

        JsonNode receivable = balance(snapshot, "1100");
        assertEquals(25500L, receivable.get("debitMinor").asLong());
        assertEquals(0L, receivable.get("creditMinor").asLong());
        assertEquals(25000L, balance(snapshot, "4000").get("creditMinor").asLong());

        JsonNode transactions = snapshot.get("transactions");
        assertEquals(1, transactions.size());
        JsonNode journal = transactions.get(0);
        assertEquals("INV-3001", journal.get("externalRef").asText());
        assertEquals("2026-12-01T09:00:00Z", journal.get("occurredAt").asText());
        JsonNode postings = journal.get("postings");
        assertEquals(2, postings.size());
        assertEquals("1100", postings.get(0).get("accountCode").asText());
        assertEquals("DEBIT", postings.get(0).get("side").asText());
        assertEquals(25000L, postings.get(0).get("amountMinor").asLong());
        assertEquals("USD", postings.get(0).get("currency").asText());
        assertEquals("4000", postings.get(1).get("accountCode").asText());
        assertEquals("CREDIT", postings.get(1).get("side").asText());

        JsonNode sources = snapshot.get("sourceDocuments");
        assertEquals(1, sources.size());
        JsonNode source = sources.get(0);
        assertEquals("20000000-0000-4000-8000-000000003001", source.get("id").asText());
        assertEquals("INV-3001", source.get("externalRef").asText());
        assertEquals(25000L, source.get("expectedAmountMinor").asLong());
        assertEquals("USD", source.get("currency").asText());
        assertEquals("1100", source.get("debitAccountCode").asText());
        assertEquals("4000", source.get("creditAccountCode").asText());
        assertEquals("2026-12-01", source.get("issuedOn").asText());
    }

    private JsonNode snapshot() throws Exception {
        ResponseEntity<String> response = rest.getForEntity("/reconcile/snapshot", String.class);
        assertEquals(HttpStatus.OK, response.getStatusCode());
        return json.readTree(response.getBody());
    }

    private static JsonNode balance(JsonNode snapshot, String code) {
        for (JsonNode row : snapshot.get("balances")) {
            if (code.equals(row.get("accountCode").asText())) {
                return row;
            }
        }
        throw new AssertionError("missing balance " + code);
    }

    private static Set<String> fieldNames(JsonNode node) {
        Set<String> names = new TreeSet<>();
        node.fieldNames().forEachRemaining(names::add);
        return names;
    }

    private static List<String> allKeys(JsonNode node) {
        List<String> keys = new ArrayList<>();
        if (node.isObject()) {
            Iterator<String> names = node.fieldNames();
            while (names.hasNext()) {
                String name = names.next();
                keys.add(name);
                keys.addAll(allKeys(node.get(name)));
            }
        } else if (node.isArray()) {
            node.forEach(child -> keys.addAll(allKeys(child)));
        }
        return keys;
    }

    private void post(String key, String body) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.set("Idempotency-Key", key);
        ResponseEntity<String> response =
                rest.postForEntity("/transactions", new HttpEntity<>(body, headers), String.class);
        assertEquals(HttpStatus.CREATED, response.getStatusCode());
    }
}
