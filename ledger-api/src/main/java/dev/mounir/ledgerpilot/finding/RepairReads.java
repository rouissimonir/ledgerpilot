package dev.mounir.ledgerpilot.finding;

import java.time.OffsetDateTime;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import dev.mounir.ledgerpilot.ledger.Side;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

/**
 * Reads the correction path uses to re-check a finding against the books before repairing it.
 * They run inside the correction transaction, so what is checked is what gets repaired.
 */
@Repository
class RepairReads {

    record Line(String accountCode, Side side, long amountMinor, String currency) {
    }

    record Header(UUID id, OffsetDateTime occurredAt) {
    }

    private final JdbcTemplate jdbc;

    RepairReads(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Transactional(propagation = Propagation.MANDATORY)
    List<Line> postings(UUID transactionId) {
        return jdbc.query("""
                SELECT a.code, p.side, p.amount_minor, p.currency
                FROM posting p
                JOIN account a ON a.id = p.account_id
                WHERE p.transaction_id = ?
                ORDER BY p.side DESC, a.code, p.amount_minor
                """,
                (rs, row) -> new Line(
                        rs.getString("code"),
                        Side.valueOf(rs.getString("side")),
                        rs.getLong("amount_minor"),
                        rs.getString("currency").trim()),
                transactionId);
    }

    @Transactional(propagation = Propagation.MANDATORY)
    List<Header> headers(List<UUID> transactionIds) {
        if (transactionIds.isEmpty()) {
            return List.of();
        }
        return jdbc.query("""
                SELECT id, occurred_at FROM transaction WHERE id = ANY (?) ORDER BY occurred_at, id::text
                """,
                (rs, row) -> new Header(rs.getObject("id", UUID.class), rs.getObject("occurred_at", OffsetDateTime.class)),
                (Object) transactionIds.toArray(UUID[]::new));
    }

    @Transactional(propagation = Propagation.MANDATORY)
    Optional<Long> sourceAmount(UUID sourceDocumentId) {
        return jdbc.query("SELECT expected_amount_minor FROM source_document WHERE id = ?",
                        (rs, row) -> rs.getLong(1), sourceDocumentId)
                .stream().findFirst();
    }

    /** Debit minus credit over every posting on that account code. */
    @Transactional(propagation = Propagation.MANDATORY)
    long postingNet(String accountCode) {
        Long net = jdbc.queryForObject("""
                SELECT COALESCE(sum(CASE WHEN p.side = 'DEBIT' THEN p.amount_minor ELSE -p.amount_minor END), 0)
                FROM posting p
                JOIN account a ON a.id = p.account_id
                WHERE a.code = ?
                """,
                Long.class, accountCode);
        return net == null ? 0 : net;
    }
}
