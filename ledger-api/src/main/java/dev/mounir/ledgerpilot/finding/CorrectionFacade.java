package dev.mounir.ledgerpilot.finding;

import java.sql.SQLException;
import java.util.UUID;

import dev.mounir.ledgerpilot.idempotency.IdempotencyRepository;
import dev.mounir.ledgerpilot.idempotency.StoredResponse;

import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;

/**
 * Not transactional, like IdempotencyFacade. If two applies race on the same finding, the loser's
 * transaction rolls back on the corr-{findingId} unique key, and the stored winner is returned.
 * A sequential second apply never gets here: it is refused on status first.
 */
@Service
public class CorrectionFacade {

    private final CorrectionService corrections;
    private final IdempotencyRepository idempotency;

    public CorrectionFacade(CorrectionService corrections, IdempotencyRepository idempotency) {
        this.corrections = corrections;
        this.idempotency = idempotency;
    }

    public StoredResponse correct(UUID findingId) {
        try {
            return corrections.applyApproved(findingId);
        } catch (DataIntegrityViolationException ex) {
            if (!isUniqueViolation(ex)) {
                throw ex;
            }
            return idempotency.findByKey(CorrectionService.key(findingId))
                    .map(stored -> new StoredResponse(stored.responseCode(), stored.responseBody()))
                    .orElseThrow(() -> ex);
        }
    }

    private static boolean isUniqueViolation(DataIntegrityViolationException ex) {
        for (Throwable current = ex; current != null; current = current.getCause()) {
            if (current instanceof SQLException sql && "23505".equals(sql.getSQLState())) {
                return true;
            }
        }
        return false;
    }
}
