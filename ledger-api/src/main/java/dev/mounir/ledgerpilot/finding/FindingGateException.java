package dev.mounir.ledgerpilot.finding;

/** A finding is in the wrong state for the request, or its evidence no longer matches. 409. */
public class FindingGateException extends RuntimeException {

    public static final String DECISION_CONFLICT = "DECISION_CONFLICT";
    public static final String FINDING_NOT_APPROVED = "FINDING_NOT_APPROVED";
    public static final String REPAIR_AMOUNT = "REPAIR_AMOUNT";

    private final String code;

    public FindingGateException(String code, String message) {
        super(message);
        this.code = code;
    }

    public String code() {
        return code;
    }
}
