package dev.mounir.ledgerpilot.api;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;

import dev.mounir.ledgerpilot.finding.CorrectionFacade;
import dev.mounir.ledgerpilot.finding.DecisionRequest;
import dev.mounir.ledgerpilot.finding.DecisionResponse;
import dev.mounir.ledgerpilot.finding.DecisionService;
import dev.mounir.ledgerpilot.finding.FindingResponse;
import dev.mounir.ledgerpilot.finding.FindingService;
import dev.mounir.ledgerpilot.finding.ProposeFindingRequest;
import dev.mounir.ledgerpilot.idempotency.StoredResponse;

import jakarta.servlet.http.HttpServletResponse;

import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class FindingController {

    private final FindingService findings;
    private final DecisionService decisions;
    private final CorrectionFacade corrections;

    public FindingController(FindingService findings, DecisionService decisions, CorrectionFacade corrections) {
        this.findings = findings;
        this.decisions = decisions;
        this.corrections = corrections;
    }

    @PostMapping(path = "/findings", consumes = MediaType.APPLICATION_JSON_VALUE,
            produces = MediaType.APPLICATION_JSON_VALUE)
    public ResponseEntity<FindingResponse> propose(@RequestBody ProposeFindingRequest request) {
        return ResponseEntity.status(HttpStatus.CREATED).body(findings.propose(request));
    }

    /** Every finding, with the same fields as one finding: no rationale and no evidence. */
    @GetMapping(path = "/findings", produces = MediaType.APPLICATION_JSON_VALUE)
    public List<FindingResponse> list() {
        return findings.list();
    }

    @GetMapping(path = "/findings/{id}", produces = MediaType.APPLICATION_JSON_VALUE)
    public FindingResponse get(@PathVariable("id") UUID id) {
        return findings.get(id);
    }

    @PostMapping(path = "/findings/{id}/decisions", consumes = MediaType.APPLICATION_JSON_VALUE,
            produces = MediaType.APPLICATION_JSON_VALUE)
    public DecisionResponse decide(@PathVariable("id") UUID id, @RequestBody DecisionRequest request) {
        return decisions.decide(id, request);
    }

    /**
     * The body is bound as a bare JsonNode and discarded: there is no field a client can use to
     * supply an amount, an account, or an idempotency key. An Idempotency-Key header is ignored.
     */
    @PostMapping(path = "/findings/{id}/correction", consumes = MediaType.APPLICATION_JSON_VALUE)
    public void correct(@PathVariable("id") UUID id,
                        @RequestBody(required = false) JsonNode ignored,
                        HttpServletResponse response) throws IOException {
        StoredResponse stored = corrections.correct(id);
        byte[] body = stored.body().getBytes(StandardCharsets.UTF_8);
        response.setStatus(stored.status());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.setContentLength(body.length);
        response.getOutputStream().write(body);
    }
}
