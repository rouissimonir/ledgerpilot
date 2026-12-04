package dev.mounir.ledgerpilot.finding;

public class FindingMalformedException extends RuntimeException {

    public FindingMalformedException() {
        super("malformed finding request");
    }
}
