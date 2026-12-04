package dev.mounir.ledgerpilot.finding;

import java.util.List;
import java.util.UUID;

import com.fasterxml.jackson.databind.JsonNode;

public record ProposeFindingRequest(
        UUID runId,
        FindingType type,
        List<String> accountCodes,
        Long amountMinor,
        String currency,
        JsonNode evidence,
        String rationale) {

    @Override
    public String toString() {
        // The rationale is free text and stays out of logs.
        return "ProposeFindingRequest[runId=" + runId + ", type=" + type + ", accountCodes=" + accountCodes
                + ", amountMinor=" + amountMinor + ", currency=" + currency + "]";
    }
}
