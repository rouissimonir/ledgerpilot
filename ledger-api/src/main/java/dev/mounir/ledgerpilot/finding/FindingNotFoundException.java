package dev.mounir.ledgerpilot.finding;

public class FindingNotFoundException extends RuntimeException {

    public FindingNotFoundException() {
        super("finding not found");
    }
}
