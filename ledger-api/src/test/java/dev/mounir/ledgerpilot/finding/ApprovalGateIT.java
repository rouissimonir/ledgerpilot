package dev.mounir.ledgerpilot.finding;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import dev.mounir.ledgerpilot.ledger.AppendRefusedException;
import dev.mounir.ledgerpilot.ledger.LedgerRepository;
import dev.mounir.ledgerpilot.ledger.Side;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.boot.test.web.server.LocalServerPort;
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
class ApprovalGateIT {

    private static final String RUN = "30000000-0000-4000-8000-000000000001";

    @Container
    @ServiceConnection
    static PostgreSQLContainer<?> postgres = new PostgreSQLContainer<>("postgres:16");

    @Autowired
    private TestRestTemplate rest;

    @Autowired
    private JdbcTemplate jdbc;

    @Autowired
    private ObjectMapper json;

    @Autowired
    private LedgerRepository ledger;

    @LocalServerPort
    private int port;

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
    void approveMissingEntryPostsTheFindingAmountOnce() throws Exception {
        String id = propose("MISSING_ENTRY", "[\"2000\", \"1000\"]", 12000, "USD");
        assertEquals("PROPOSED", get(id).get("status").asText());
        assertEquals(0, count("SELECT count(*) FROM transaction"));
        assertEquals(1, count("SELECT count(*) FROM outbox WHERE topic = 'ledger.reconciliation.proposed'"));

        ResponseEntity<String> decided = decide(id, "APPROVED", "monir");
        assertEquals(HttpStatus.OK, decided.getStatusCode());
        assertEquals("APPROVED", json.readTree(decided.getBody()).get("status").asText());
        assertEquals(0, count("SELECT count(*) FROM transaction"));
        assertEquals(1, count("SELECT count(*) FROM outbox WHERE topic = 'ledger.reconciliation.decided'"));

        // The client sends an amount and a key; the server ignores both.
        ResponseEntity<String> corrected = correct(id, "{\"amountMinor\": 1}", "client-key");
        assertEquals(HttpStatus.CREATED, corrected.getStatusCode());
        UUID transactionId = UUID.fromString(json.readTree(corrected.getBody()).get("transactionId").asText());

        assertEquals(1, count("SELECT count(*) FROM transaction"));
        assertEquals(12000, count("SELECT amount_minor FROM posting p JOIN account a ON a.id = p.account_id "
                + "WHERE a.code = '2000' AND p.side = 'DEBIT'"));
        assertEquals(12000, count("SELECT amount_minor FROM posting p JOIN account a ON a.id = p.account_id "
                + "WHERE a.code = '1000' AND p.side = 'CREDIT'"));
        assertEquals(id, jdbc.queryForObject("SELECT corrects_finding_id::text FROM transaction", String.class));
        assertEquals("corr-" + id, jdbc.queryForObject("SELECT idempotency_key FROM transaction", String.class));
        assertEquals(0, count("SELECT count(*) FROM idempotency_record WHERE key = 'client-key'"));

        JsonNode finding = get(id);
        assertEquals("CORRECTED", finding.get("status").asText());
        assertEquals(transactionId.toString(), finding.get("correctionTransactionId").asText());
        assertEquals("monir", finding.get("actor").asText());
        assertFalse(finding.has("rationale"));
        assertFalse(finding.has("evidence"));
    }

    @Test
    void rejectWritesNothingAndBlocksCorrection() throws Exception {
        String id = propose("MISSING_ENTRY", "[\"2000\", \"1000\"]", 12000, "USD");
        assertEquals(HttpStatus.OK, decide(id, "REJECTED", "monir").getStatusCode());

        ResponseEntity<String> corrected = correct(id, "{}", null);
        assertEquals(HttpStatus.CONFLICT, corrected.getStatusCode());
        assertEquals("FINDING_NOT_APPROVED", json.readTree(corrected.getBody()).get("code").asText());
        assertEquals(0, count("SELECT count(*) FROM transaction"));
        assertEquals("REJECTED", get(id).get("status").asText());

        // A decision is final.
        ResponseEntity<String> again = decide(id, "APPROVED", "monir");
        assertEquals(HttpStatus.CONFLICT, again.getStatusCode());
        assertEquals("DECISION_CONFLICT", json.readTree(again.getBody()).get("code").asText());
    }

    @Test
    void proposedFindingCannotBeCorrected() throws Exception {
        String id = propose("MISSING_ENTRY", "[\"2000\", \"1000\"]", 12000, "USD");
        ResponseEntity<String> corrected = correct(id, "{}", null);
        assertEquals(HttpStatus.CONFLICT, corrected.getStatusCode());
        assertEquals(0, count("SELECT count(*) FROM transaction"));
    }

    @Test
    void secondCorrectionDoesNotPostAgain() throws Exception {
        String id = propose("MISSING_ENTRY", "[\"2000\", \"1000\"]", 12000, "USD");
        decide(id, "APPROVED", "monir");
        assertEquals(HttpStatus.CREATED, correct(id, "{}", null).getStatusCode());

        ResponseEntity<String> second = correct(id, "{}", null);
        assertEquals(HttpStatus.CONFLICT, second.getStatusCode());
        assertEquals("FINDING_NOT_APPROVED", json.readTree(second.getBody()).get("code").asText());
        assertEquals(1, count("SELECT count(*) FROM transaction"));
        assertEquals(2, count("SELECT count(*) FROM posting"));
    }

    @Test
    void balanceDriftRecomputesTheRow() throws Exception {
        postTransaction("drift-1", "1100", "4000", 25000);
        jdbc.update("UPDATE account_balance SET debit_minor = debit_minor + 500 "
                + "WHERE account_id = (SELECT id FROM account WHERE code = '1100')");

        String id = propose("BALANCE_DRIFT", "[\"1100\"]", 500, "USD");
        decide(id, "APPROVED", "monir");
        ResponseEntity<String> corrected = correct(id, "{}", null);
        assertEquals(HttpStatus.OK, corrected.getStatusCode());
        JsonNode body = json.readTree(corrected.getBody());
        assertEquals("CORRECTED", body.get("status").asText());
        assertTrue(body.get("correctionTransactionId").isNull());

        assertEquals(25000, count("SELECT debit_minor FROM account_balance "
                + "WHERE account_id = (SELECT id FROM account WHERE code = '1100')"));
        assertEquals(1, count("SELECT count(*) FROM transaction"));
    }

    @Test
    void currencyMismatchIsAcknowledged() throws Exception {
        String id = propose("CURRENCY_MISMATCH", "[\"5000\", \"2000\"]", 75000, "USD");
        decide(id, "APPROVED", "monir");
        ResponseEntity<String> corrected = correct(id, "{}", null);
        assertEquals(HttpStatus.OK, corrected.getStatusCode());
        assertEquals("ACKNOWLEDGED", get(id).get("status").asText());
        assertEquals(0, count("SELECT count(*) FROM transaction"));
    }

    @Test
    void unbalancedJournalGetsItsMissingLine() throws Exception {
        UUID original = insertUnbalanced();
        String id = proposeWith("UNBALANCED_JOURNAL", "[\"1000\", \"2000\"]", 100, "USD",
                "{\"transactionIds\": [\"" + original + "\"]}");
        decide(id, "APPROVED", "monir");
        ResponseEntity<String> corrected = correct(id, "{}", null);
        assertEquals(HttpStatus.OK, corrected.getStatusCode());
        assertEquals(original.toString(), json.readTree(corrected.getBody()).get("correctionTransactionId").asText());

        assertEquals(1, count("SELECT count(*) FROM transaction"));
        assertEquals(0, count("SELECT sum(CASE WHEN side = 'DEBIT' THEN amount_minor ELSE -amount_minor END) "
                + "FROM posting"));
        assertEquals(1, count("SELECT count(*) FROM idempotency_record WHERE key = 'corr-" + id + "'"));
    }

    @Test
    void wrongRepairAmountIsRefused() throws Exception {
        UUID original = insertUnbalanced();
        String id = proposeWith("UNBALANCED_JOURNAL", "[\"1000\", \"2000\"]", 999, "USD",
                "{\"transactionIds\": [\"" + original + "\"]}");
        decide(id, "APPROVED", "monir");
        ResponseEntity<String> corrected = correct(id, "{}", null);
        assertEquals(HttpStatus.CONFLICT, corrected.getStatusCode());
        assertEquals("REPAIR_AMOUNT", json.readTree(corrected.getBody()).get("code").asText());
        assertEquals("APPROVED", get(id).get("status").asText());
    }

    @Test
    void appendPostingRefusesOtherTypes() {
        UUID accountId = jdbc.queryForObject("SELECT id FROM account WHERE code = '1000'", UUID.class);
        assertThrows(AppendRefusedException.class, () -> ledger.appendPosting(
                FindingType.MISSING_ENTRY, UUID.randomUUID(), accountId, Side.DEBIT, 100, "USD"));
    }

    @Test
    void evidenceWithFreeTextIsRejected() {
        ResponseEntity<String> response = postJson("/findings", body("MISSING_ENTRY", "[\"2000\", \"1000\"]", 1,
                "USD", "{\"note\": \"customer name\"}"));
        assertEquals(HttpStatus.BAD_REQUEST, response.getStatusCode());
        assertEquals(0, count("SELECT count(*) FROM finding"));
    }

    @Test
    void correctionKeysAreReserved() {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.set("Idempotency-Key", "corr-" + UUID.randomUUID());
        ResponseEntity<String> response = rest.postForEntity("/transactions",
                new HttpEntity<>(transactionBody("1000", "3000", 100), headers), String.class);
        assertEquals(HttpStatus.BAD_REQUEST, response.getStatusCode());
    }

    @Test
    void unknownFindingIsNotFound() {
        ResponseEntity<String> response = rest.getForEntity("/findings/" + UUID.randomUUID(), String.class);
        assertEquals(HttpStatus.NOT_FOUND, response.getStatusCode());
    }

    @Test
    void listFindingsReturnsEveryRowWithoutRationaleOrEvidence() throws Exception {
        ResponseEntity<String> empty = rest.getForEntity("/findings", String.class);
        assertEquals(HttpStatus.OK, empty.getStatusCode());
        assertEquals(0, json.readTree(empty.getBody()).size());
        assertTrue(json.readTree(empty.getBody()).isArray());

        // Inserted out of type order on purpose.
        String missing = proposeWith("MISSING_ENTRY", "[\"2000\", \"1000\"]", 12000, "USD",
                "{\"transactionIds\": [], \"expectedAmountMinor\": 12000}");
        String drift = propose("BALANCE_DRIFT", "[\"1000\"]", 500, "USD");
        long transactions = count("SELECT count(*) FROM transaction");
        long outbox = count("SELECT count(*) FROM outbox");

        ResponseEntity<String> listed = rest.getForEntity("/findings", String.class);
        assertEquals(HttpStatus.OK, listed.getStatusCode());
        JsonNode rows = json.readTree(listed.getBody());
        assertEquals(2, rows.size());
        assertEquals(drift, rows.get(0).get("findingId").asText());
        assertEquals("BALANCE_DRIFT", rows.get(0).get("type").asText());
        assertEquals(missing, rows.get(1).get("findingId").asText());
        assertEquals("MISSING_ENTRY", rows.get(1).get("type").asText());
        for (JsonNode row : rows) {
            for (String field : new String[] {"findingId", "runId", "type", "status", "accountCodes", "amountMinor",
                    "currency", "actor", "decidedAt", "correctionTransactionId"}) {
                assertTrue(row.has(field), field);
            }
            assertEquals(10, row.size());
            assertEquals("PROPOSED", row.get("status").asText());
            assertEquals(RUN, row.get("runId").asText());
            assertTrue(row.get("actor").isNull());
            assertTrue(row.get("decidedAt").isNull());
            assertTrue(row.get("correctionTransactionId").isNull());
        }
        assertEquals("2000", rows.get(1).get("accountCodes").get(0).asText());
        assertEquals(12000, rows.get(1).get("amountMinor").asLong());
        assertTrue(rows.get(1).get("amountMinor").isIntegralNumber());
        for (String text : new String[] {"scanner rule", "rationale", "evidence", "description",
                "expectedAmountMinor"}) {
            assertFalse(listed.getBody().contains(text), text);
        }
        assertEquals(transactions, count("SELECT count(*) FROM transaction"));
        assertEquals(outbox, count("SELECT count(*) FROM outbox"));
    }

    @Test
    void demoPageOriginIsAllowedAndOtherOriginsAreNot() throws Exception {
        String id = UUID.randomUUID().toString();

        HttpResponse<String> listPreflight = preflight("/findings", "http://127.0.0.1:8088", "GET", null);
        assertEquals("http://127.0.0.1:8088", allowOrigin(listPreflight));

        for (String path : new String[] {"/findings/" + id + "/decisions", "/findings/" + id + "/correction"}) {
            HttpResponse<String> response = preflight(path, "http://localhost:8088", "POST", "content-type");
            assertEquals("http://localhost:8088", allowOrigin(response), path);
            String methods = response.headers().firstValue("Access-Control-Allow-Methods").orElse("");
            assertTrue(methods.contains("POST"), methods);
            assertFalse("true".equals(response.headers().firstValue("Access-Control-Allow-Credentials").orElse(null)));
        }

        HttpResponse<String> get = send(HttpRequest.newBuilder(uri("/findings"))
                .header("Origin", "http://localhost:8088").GET().build());
        assertEquals(200, get.statusCode());
        assertEquals("http://localhost:8088", allowOrigin(get));

        HttpResponse<String> evilGet = send(HttpRequest.newBuilder(uri("/findings"))
                .header("Origin", "https://evil.example").GET().build());
        HttpResponse<String> evilPreflight = preflight("/findings/" + id + "/decisions", "https://evil.example",
                "POST", "content-type");
        for (HttpResponse<String> response : java.util.List.of(evilGet, evilPreflight)) {
            String origin = allowOrigin(response);
            assertFalse("https://evil.example".equals(origin));
            assertFalse("*".equals(origin));
            assertFalse("true".equals(response.headers().firstValue("Access-Control-Allow-Credentials").orElse(null)));
        }

        // The page has no business with the journal routes.
        HttpResponse<String> transactions = preflight("/transactions", "http://localhost:8088", "POST",
                "content-type");
        assertEquals(null, allowOrigin(transactions));
    }

    @Test
    void approveClickThenSecondClickPostsOneJournal() throws Exception {
        String id = propose("MISSING_ENTRY", "[\"2000\", \"1000\"]", 12000, "USD");

        assertEquals(HttpStatus.OK, decide(id, "APPROVED", "monir").getStatusCode());
        assertEquals(HttpStatus.CREATED, correct(id, "{}", null).getStatusCode());
        assertEquals(1, count("SELECT count(*) FROM transaction"));
        assertEquals("corr-" + id, jdbc.queryForObject("SELECT idempotency_key FROM transaction", String.class));
        assertEquals(1, count("SELECT count(*) FROM outbox WHERE topic = 'ledger.reconciliation.decided'"));
        assertEquals(1, count("SELECT count(*) FROM outbox WHERE topic = 'ledger.transactions.posted'"));

        ResponseEntity<String> secondDecision = decide(id, "APPROVED", "monir");
        assertEquals(HttpStatus.CONFLICT, secondDecision.getStatusCode());
        assertEquals("DECISION_CONFLICT", json.readTree(secondDecision.getBody()).get("code").asText());
        ResponseEntity<String> secondCorrection = correct(id, "{}", null);
        assertEquals(HttpStatus.CONFLICT, secondCorrection.getStatusCode());
        assertEquals("FINDING_NOT_APPROVED", json.readTree(secondCorrection.getBody()).get("code").asText());

        assertEquals(1, count("SELECT count(*) FROM transaction"));
        assertEquals(2, count("SELECT count(*) FROM posting"));
        assertEquals(1, count("SELECT count(*) FROM outbox WHERE topic = 'ledger.reconciliation.decided'"));
        assertEquals(1, count("SELECT count(*) FROM outbox WHERE topic = 'ledger.transactions.posted'"));
    }

    private URI uri(String path) {
        return URI.create("http://localhost:" + port + path);
    }

    // java.net.http lets a test set Origin and the Access-Control-Request-* headers.
    private HttpResponse<String> preflight(String path, String origin, String method, String headers)
            throws Exception {
        HttpRequest.Builder request = HttpRequest.newBuilder(uri(path))
                .method("OPTIONS", HttpRequest.BodyPublishers.noBody())
                .header("Origin", origin)
                .header("Access-Control-Request-Method", method);
        if (headers != null) {
            request.header("Access-Control-Request-Headers", headers);
        }
        return send(request.build());
    }

    private static HttpResponse<String> send(HttpRequest request) throws Exception {
        try (HttpClient client = HttpClient.newHttpClient()) {
            return client.send(request, HttpResponse.BodyHandlers.ofString());
        }
    }

    private static String allowOrigin(HttpResponse<String> response) {
        return response.headers().firstValue("Access-Control-Allow-Origin").orElse(null);
    }

    private UUID insertUnbalanced() {
        UUID transactionId = jdbc.queryForObject("""
                INSERT INTO transaction (idempotency_key, description, occurred_at)
                VALUES ('seed-unbalanced', 'seed', now()) RETURNING id
                """, UUID.class);
        jdbc.update("""
                INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
                SELECT ?, id, 'DEBIT', 5000, 'USD' FROM account WHERE code = '1000'
                """, transactionId);
        jdbc.update("""
                INSERT INTO posting (transaction_id, account_id, side, amount_minor, currency)
                SELECT ?, id, 'CREDIT', 4900, 'USD' FROM account WHERE code = '2000'
                """, transactionId);
        return transactionId;
    }

    private String propose(String type, String codes, long amount, String currency) throws Exception {
        return proposeWith(type, codes, amount, currency, "{\"transactionIds\": []}");
    }

    private String proposeWith(String type, String codes, long amount, String currency, String evidence)
            throws Exception {
        ResponseEntity<String> response = postJson("/findings", body(type, codes, amount, currency, evidence));
        assertEquals(HttpStatus.CREATED, response.getStatusCode(), response.getBody());
        return json.readTree(response.getBody()).get("findingId").asText();
    }

    private static String body(String type, String codes, long amount, String currency, String evidence) {
        return """
                {"runId": "%s", "type": "%s", "accountCodes": %s, "amountMinor": %d, "currency": "%s",
                 "evidence": %s, "rationale": "scanner rule"}
                """.formatted(RUN, type, codes, amount, currency, evidence);
    }

    private ResponseEntity<String> decide(String id, String decision, String actor) {
        return postJson("/findings/" + id + "/decisions",
                "{\"decision\": \"" + decision + "\", \"actor\": \"" + actor + "\"}");
    }

    private ResponseEntity<String> correct(String id, String body, String key) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        if (key != null) {
            headers.set("Idempotency-Key", key);
        }
        return rest.postForEntity("/findings/" + id + "/correction", new HttpEntity<>(body, headers), String.class);
    }

    private JsonNode get(String id) throws Exception {
        ResponseEntity<String> response = rest.getForEntity("/findings/" + id, String.class);
        assertEquals(HttpStatus.OK, response.getStatusCode());
        return json.readTree(response.getBody());
    }

    private void postTransaction(String key, String debit, String credit, long amount) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        headers.set("Idempotency-Key", key);
        ResponseEntity<String> response = rest.postForEntity("/transactions",
                new HttpEntity<>(transactionBody(debit, credit, amount), headers), String.class);
        assertEquals(HttpStatus.CREATED, response.getStatusCode());
    }

    private static String transactionBody(String debit, String credit, long amount) {
        return """
                {"externalRef": "INV-1", "description": "test", "occurredAt": "2026-12-01T09:00:00Z",
                 "postings": [
                   {"accountCode": "%s", "side": "DEBIT", "amountMinor": %d, "currency": "USD"},
                   {"accountCode": "%s", "side": "CREDIT", "amountMinor": %d, "currency": "USD"}]}
                """.formatted(debit, amount, credit, amount);
    }

    private ResponseEntity<String> postJson(String path, String body) {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        return rest.postForEntity(path, new HttpEntity<>(body, headers), String.class);
    }

    private long count(String sql) {
        Long value = jdbc.queryForObject(sql, Long.class);
        return value == null ? 0 : value;
    }
}
