package dev.mounir.ledgerpilot.ledger;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Transactional;

@Repository
public class TransactionQueryRepository {

    private final JdbcTemplate jdbc;

    public TransactionQueryRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Transactional(readOnly = true)
    public Optional<TransactionView> findById(UUID id) {
        List<TransactionView> headers = jdbc.query("""
                SELECT id, external_ref, occurred_at, corrects_finding_id
                FROM transaction
                WHERE id = ?
                """,
                (rs, row) -> new TransactionView(
                        rs.getObject("id", UUID.class),
                        rs.getString("external_ref"),
                        rs.getObject("occurred_at", OffsetDateTime.class).toInstant(),
                        rs.getObject("corrects_finding_id", UUID.class),
                        List.of()),
                id);
        if (headers.isEmpty()) {
            return Optional.empty();
        }
        TransactionView header = headers.get(0);
        List<TransactionView.PostingView> postings = jdbc.query("""
                SELECT a.code, p.side, p.amount_minor, p.currency
                FROM posting p
                JOIN account a ON a.id = p.account_id
                WHERE p.transaction_id = ?
                ORDER BY p.side DESC, a.code, p.amount_minor
                """,
                (rs, row) -> new TransactionView.PostingView(
                        rs.getString("code"),
                        Side.valueOf(rs.getString("side")),
                        rs.getLong("amount_minor"),
                        rs.getString("currency").trim()),
                id);
        return Optional.of(new TransactionView(
                header.transactionId(),
                header.externalRef(),
                header.occurredAt(),
                header.correctsFindingId(),
                postings));
    }
}
