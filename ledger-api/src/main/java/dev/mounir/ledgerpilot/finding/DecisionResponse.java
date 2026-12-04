package dev.mounir.ledgerpilot.finding;

import java.util.UUID;

public record DecisionResponse(UUID findingId, FindingStatus status, String actor) {
}
