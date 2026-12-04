package dev.mounir.ledgerpilot.ledger;

public class AppendRefusedException extends RuntimeException {

    public AppendRefusedException() {
        super("only an unbalanced journal can be appended");
    }
}
