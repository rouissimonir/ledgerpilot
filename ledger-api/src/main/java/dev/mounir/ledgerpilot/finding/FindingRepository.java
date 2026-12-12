package dev.mounir.ledgerpilot.finding;

import java.sql.Array;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.Arrays;
import java.util.List;
import java.util.Optional;
import java.util.UUID;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;
import org.springframework.transaction.annotation.Propagation;
import org.springframework.transaction.annotation.Transactional;

@Repository
public class FindingRepository {

    private static final String COLUMNS = """
            id, run_id, type, status, account_codes, amount_minor, currency, evidence::text AS evidence,
            decision_actor, decided_at, correction_transaction_id
            """;

    private final JdbcTemplate jdbc;

    public FindingRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public UUID insert(UUID runId, FindingType type, List<String> accountCodes, long amountMinor,
                       String currency, String evidenceJson, String rationale) {
        return jdbc.queryForObject("""
                INSERT INTO finding (run_id, type, status, account_codes, amount_minor, currency, evidence, rationale)
                VALUES (?, ?, 'PROPOSED', ?, ?, ?, ?::jsonb, ?)
                RETURNING id
                """,
                (rs, row) -> rs.getObject(1, UUID.class),
                runId, type.name(), accountCodes.toArray(String[]::new), amountMinor, currency, evidenceJson, rationale);
    }

    /** First statement of every decision and correction transaction. */
    @Transactional(propagation = Propagation.MANDATORY)
    public Optional<FindingRow> lockById(UUID id) {
        return jdbc.query("SELECT " + COLUMNS + " FROM finding WHERE id = ? FOR UPDATE", FindingRepository::map, id)
                .stream().findFirst();
    }

    @Transactional(readOnly = true)
    public Optional<FindingRow> findById(UUID id) {
        return jdbc.query("SELECT " + COLUMNS + " FROM finding WHERE id = ?", FindingRepository::map, id)
                .stream().findFirst();
    }

    /** Every finding in the closed type order, then by id. Same columns as one finding: no rationale. */
    @Transactional(readOnly = true)
    public List<FindingRow> list() {
        String[] typeOrder = Arrays.stream(FindingType.values()).map(Enum::name).toArray(String[]::new);
        return jdbc.query("SELECT " + COLUMNS + " FROM finding ORDER BY array_position(?::text[], type::text), id",
                FindingRepository::map, (Object) typeOrder);
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void decide(UUID id, FindingStatus status, String actor, Instant decidedAt) {
        jdbc.update("UPDATE finding SET status = ?, decision_actor = ?, decided_at = ? WHERE id = ?",
                status.name(), actor, OffsetDateTime.ofInstant(decidedAt, ZoneOffset.UTC), id);
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void markCorrected(UUID id, UUID correctionTransactionId) {
        jdbc.update("UPDATE finding SET status = 'CORRECTED', correction_transaction_id = ? WHERE id = ?",
                correctionTransactionId, id);
    }

    @Transactional(propagation = Propagation.MANDATORY)
    public void markAcknowledged(UUID id) {
        jdbc.update("UPDATE finding SET status = 'ACKNOWLEDGED' WHERE id = ?", id);
    }

    private static FindingRow map(ResultSet rs, int row) throws SQLException {
        Array codes = rs.getArray("account_codes");
        OffsetDateTime decidedAt = rs.getObject("decided_at", OffsetDateTime.class);
        return new FindingRow(
                rs.getObject("id", UUID.class),
                rs.getObject("run_id", UUID.class),
                FindingType.valueOf(rs.getString("type")),
                FindingStatus.valueOf(rs.getString("status")),
                List.copyOf(Arrays.asList((String[]) codes.getArray())),
                rs.getLong("amount_minor"),
                rs.getString("currency").trim(),
                rs.getString("evidence"),
                rs.getString("decision_actor"),
                decidedAt == null ? null : decidedAt.toInstant(),
                rs.getObject("correction_transaction_id", UUID.class));
    }
}
