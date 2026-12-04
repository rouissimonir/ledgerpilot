package dev.mounir.ledgerpilot.reconcile;

import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import dev.mounir.ledgerpilot.ledger.Side;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;

@Repository
public class SnapshotRepository {

    private final JdbcTemplate jdbc;

    public SnapshotRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    /**
     * Read-only, and REPEATABLE READ so balances, postings, and source documents all come from
     * the same moment. The description column is never selected.
     */
    @Transactional(readOnly = true, isolation = Isolation.REPEATABLE_READ)
    public ReconcileSnapshot load() {
        List<ReconcileSnapshot.Balance> balances = jdbc.query("""
                SELECT a.code, b.debit_minor, b.credit_minor
                FROM account_balance b
                JOIN account a ON a.id = b.account_id
                ORDER BY a.code
                """,
                (rs, row) -> new ReconcileSnapshot.Balance(
                        rs.getString("code"),
                        rs.getLong("debit_minor"),
                        rs.getLong("credit_minor")));

        Map<UUID, TransactionHeader> headers = new LinkedHashMap<>();
        jdbc.query("""
                SELECT id, external_ref, occurred_at
                FROM transaction
                ORDER BY occurred_at, id
                """,
                rs -> {
                    UUID id = rs.getObject("id", UUID.class);
                    headers.put(id, new TransactionHeader(
                            id,
                            rs.getString("external_ref"),
                            rs.getObject("occurred_at", OffsetDateTime.class),
                            new ArrayList<>()));
                });
        jdbc.query("""
                SELECT p.transaction_id, a.code, p.side, p.amount_minor, p.currency
                FROM posting p
                JOIN account a ON a.id = p.account_id
                ORDER BY p.transaction_id, p.side DESC, a.code, p.amount_minor
                """,
                rs -> {
                    TransactionHeader header = headers.get(rs.getObject("transaction_id", UUID.class));
                    if (header != null) {
                        header.postings().add(new ReconcileSnapshot.Posting(
                                rs.getString("code"),
                                Side.valueOf(rs.getString("side")),
                                rs.getLong("amount_minor"),
                                rs.getString("currency").trim()));
                    }
                });
        List<ReconcileSnapshot.Transaction> transactions = headers.values().stream()
                .map(h -> new ReconcileSnapshot.Transaction(
                        h.id(), h.externalRef(), h.occurredAt().toInstant(), List.copyOf(h.postings())))
                .toList();

        List<ReconcileSnapshot.SourceDocument> sources = jdbc.query("""
                SELECT id, external_ref, expected_amount_minor, currency,
                       debit_account_code, credit_account_code, issued_on
                FROM source_document
                ORDER BY external_ref
                """,
                (rs, row) -> new ReconcileSnapshot.SourceDocument(
                        rs.getObject("id", UUID.class),
                        rs.getString("external_ref"),
                        rs.getLong("expected_amount_minor"),
                        rs.getString("currency").trim(),
                        rs.getString("debit_account_code"),
                        rs.getString("credit_account_code"),
                        rs.getObject("issued_on", LocalDate.class)));

        return new ReconcileSnapshot(balances, transactions, sources);
    }

    private record TransactionHeader(
            UUID id, String externalRef, OffsetDateTime occurredAt, List<ReconcileSnapshot.Posting> postings) {
    }
}
