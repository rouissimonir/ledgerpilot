package dev.mounir.ledgerpilot.finding;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.UUID;

import dev.mounir.ledgerpilot.outbox.OutboxRepository;
import dev.mounir.ledgerpilot.outbox.OutboxTopics;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Records a human decision. It writes the finding and one outbox event, never a journal. */
@Service
public class DecisionService {

    private final FindingRepository findings;
    private final OutboxRepository outbox;

    public DecisionService(FindingRepository findings, OutboxRepository outbox) {
        this.findings = findings;
        this.outbox = outbox;
    }

    @Transactional
    public DecisionResponse decide(UUID id, DecisionRequest request) {
        FindingStatus decision = parse(request);
        String actor = request.actor().strip();
        FindingRow finding = findings.lockById(id).orElseThrow(FindingNotFoundException::new);
        if (finding.status() != FindingStatus.PROPOSED) {
            throw new FindingGateException(FindingGateException.DECISION_CONFLICT, "finding is already decided");
        }
        Instant decidedAt = Instant.now().truncatedTo(ChronoUnit.MILLIS);
        findings.decide(id, decision, actor, decidedAt);
        UUID eventId = UUID.randomUUID();
        outbox.insert(eventId, OutboxTopics.RECONCILIATION_DECIDED, id.toString(),
                FindingEvents.decided(eventId, decidedAt, id, decision, actor));
        return new DecisionResponse(id, decision, actor);
    }

    private static FindingStatus parse(DecisionRequest request) {
        if (request == null || request.actor() == null || request.actor().isBlank()
                || request.actor().length() > 255) {
            throw new FindingMalformedException();
        }
        if ("APPROVED".equals(request.decision())) {
            return FindingStatus.APPROVED;
        }
        if ("REJECTED".equals(request.decision())) {
            return FindingStatus.REJECTED;
        }
        throw new FindingMalformedException();
    }
}
