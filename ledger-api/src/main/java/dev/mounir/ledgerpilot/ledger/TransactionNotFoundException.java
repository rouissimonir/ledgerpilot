package dev.mounir.ledgerpilot.ledger;

public class TransactionNotFoundException extends RuntimeException {

    public TransactionNotFoundException() {
        super("transaction not found");
    }
}
