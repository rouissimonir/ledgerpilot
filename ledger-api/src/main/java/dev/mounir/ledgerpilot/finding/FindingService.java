package dev.mounir.ledgerpilot.finding;

import java.time.Instant;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import java.util.regex.Pattern;

import com.fasterxml.jackson.databind.JsonNode;

import dev.mounir.ledgerpilot.outbox.OutboxRepository;
import dev.mounir.ledgerpilot.outbox.OutboxTopics;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/** Stores scanner findings as PROPOSED and reads them back. Proposing never posts anything. */
@Service
public class FindingService {

    private static final Set<String> EVIDENCE_KEYS =
            Set.of("transactionIds", "sourceDocumentIds", "expectedAmountMinor", "actualAmountMinor");
    private static final Pattern CURRENCY = Pattern.compile("[A-Z]{3}");
    private static final int MAX_RATIONALE = 2000;

    private final FindingRepository findings;
    private final OutboxRepository outbox;

    public FindingService(FindingRepository findings, OutboxRepository outbox) {
        this.findings = findings;
        this.outbox = outbox;
    }

    @Transactional
    public FindingResponse propose(ProposeFindingRequest request) {
        List<String> evidenceIds = validate(request);
        UUID id = findings.insert(request.runId(), request.type(), request.accountCodes(), request.amountMinor(),
                request.currency(), request.evidence().toString(), request.rationale());
        UUID eventId = UUID.randomUUID();
        outbox.insert(eventId, OutboxTopics.RECONCILIATION_PROPOSED, id.toString(),
                FindingEvents.proposed(eventId, Instant.now().truncatedTo(ChronoUnit.MILLIS), id, request.runId(),
                        request.type(), request.accountCodes(), request.amountMinor(), request.currency(),
                        evidenceIds));
        return FindingResponse.of(findings.lockById(id).orElseThrow(FindingNotFoundException::new));
    }

    public FindingResponse get(UUID id) {
        return findings.findById(id).map(FindingResponse::of).orElseThrow(FindingNotFoundException::new);
    }

    @Transactional(readOnly = true)
    public List<FindingResponse> list() {
        return findings.list().stream().map(FindingResponse::of).toList();
    }

    /** Evidence may carry ids and the two figures, nothing else: no free text reaches the table. */
    private static List<String> validate(ProposeFindingRequest request) {
        if (request == null
                || request.runId() == null
                || request.type() == null
                || request.amountMinor() == null || request.amountMinor() < 1
                || request.currency() == null || !CURRENCY.matcher(request.currency()).matches()
                || request.accountCodes() == null || request.accountCodes().isEmpty()
                || request.accountCodes().size() > 8
                || request.accountCodes().stream().anyMatch(code -> code == null || code.isBlank())
                || request.rationale() == null || request.rationale().isBlank()
                || request.rationale().length() > MAX_RATIONALE
                || request.evidence() == null || !request.evidence().isObject()) {
            throw new FindingMalformedException();
        }
        List<String> ids = new ArrayList<>();
        Iterator<String> keys = request.evidence().fieldNames();
        while (keys.hasNext()) {
            String key = keys.next();
            JsonNode value = request.evidence().get(key);
            if (!EVIDENCE_KEYS.contains(key)) {
                throw new FindingMalformedException();
            }
            if (key.endsWith("Ids")) {
                if (!value.isArray()) {
                    throw new FindingMalformedException();
                }
                for (JsonNode id : value) {
                    if (!id.isTextual()) {
                        throw new FindingMalformedException();
                    }
                    try {
                        ids.add(UUID.fromString(id.asText()).toString());
                    } catch (IllegalArgumentException ex) {
                        throw new FindingMalformedException();
                    }
                }
            } else if (!value.isIntegralNumber()) {
                throw new FindingMalformedException();
            }
        }
        return ids;
    }
}
