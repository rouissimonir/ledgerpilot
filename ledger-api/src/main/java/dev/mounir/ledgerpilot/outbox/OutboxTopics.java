package dev.mounir.ledgerpilot.outbox;

public final class OutboxTopics {

    public static final String TRANSACTIONS_POSTED = "ledger.transactions.posted";
    public static final String TRANSACTION_POSTED_TYPE = "ledger.transaction.posted";
    public static final String RECONCILIATION_PROPOSED = "ledger.reconciliation.proposed";
    public static final String RECONCILIATION_DECIDED = "ledger.reconciliation.decided";

    private OutboxTopics() {
    }
}
