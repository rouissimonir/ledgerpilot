package dev.mounir.ledgerpilot.finding;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Collection;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.UUID;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;

import dev.mounir.ledgerpilot.account.AccountRepository;
import dev.mounir.ledgerpilot.idempotency.IdempotencyRepository;
import dev.mounir.ledgerpilot.idempotency.RequestHasher;
import dev.mounir.ledgerpilot.idempotency.StoredResponse;
import dev.mounir.ledgerpilot.ledger.JsonText;
import dev.mounir.ledgerpilot.ledger.LedgerRejectedException;
import dev.mounir.ledgerpilot.ledger.LedgerRepository;
import dev.mounir.ledgerpilot.ledger.LedgerService;
import dev.mounir.ledgerpilot.ledger.PostTransactionCommand;
import dev.mounir.ledgerpilot.ledger.PostingLine;
import dev.mounir.ledgerpilot.ledger.Side;

import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * Applies the repair for one approved finding. The repair is built here, in Java, from the
 * finding row: type, account codes, amount, and currency. Evidence contributes ids only, and
 * those ids are re-read from the books. Nothing in the HTTP request is an input.
 */
@Service
public class CorrectionService {

    public static final String SUSPENSE_CODE = "9999";
    public static final String SUSPENSE_OFFSET_CODE = "3000";
    public static final String REPAIR_NOT_READY = "REPAIR_NOT_READY";

    private final FindingRepository findings;
    private final RepairReads reads;
    private final LedgerService ledgerService;
    private final LedgerRepository ledger;
    private final AccountRepository accounts;
    private final IdempotencyRepository idempotency;
    private final ObjectMapper json;

    public CorrectionService(FindingRepository findings, RepairReads reads, LedgerService ledgerService,
                             LedgerRepository ledger, AccountRepository accounts,
                             IdempotencyRepository idempotency, ObjectMapper json) {
        this.findings = findings;
        this.reads = reads;
        this.ledgerService = ledgerService;
        this.ledger = ledger;
        this.accounts = accounts;
        this.idempotency = idempotency;
        this.json = json;
    }

    public static String key(UUID findingId) {
        return "corr-" + findingId;
    }

    @Transactional
    public StoredResponse applyApproved(UUID findingId) {
        FindingRow finding = findings.lockById(findingId).orElseThrow(FindingNotFoundException::new);
        if (finding.status() != FindingStatus.APPROVED) {
            throw new FindingGateException(FindingGateException.FINDING_NOT_APPROVED, "finding is not approved");
        }
        return switch (finding.type()) {
            case BALANCE_DRIFT -> recompute(finding);
            case CURRENCY_MISMATCH -> acknowledge(finding);
            case UNBALANCED_JOURNAL -> appendMissingLine(finding);
            case MISSING_ENTRY, SWAPPED_SIDES, ROUNDING_GAP -> journal(finding, pair(finding, false));
            case WRONG_ACCOUNT -> journal(finding, reclass(finding));
            case AMOUNT_MISMATCH -> journal(finding, amountGap(finding));
            case DUPLICATE_EVENT -> journal(finding, reverseExtra(finding));
            case SUSPENSE_BALANCE -> journal(finding, clearSuspense(finding));
        };
    }

    private StoredResponse recompute(FindingRow finding) {
        Map<String, UUID> ids = accounts.findIdsByCodes(finding.accountCodes());
        if (ids.size() != finding.accountCodes().stream().distinct().count()) {
            throw new LedgerRejectedException(LedgerRejectedException.UNKNOWN_ACCOUNT, "unknown account code");
        }
        Collection<UUID> accountIds = ids.values();
        ledger.lockBalances(accountIds);
        for (UUID accountId : accountIds) {
            ledger.recomputeBalance(accountId);
        }
        findings.markCorrected(finding.id(), null);
        return new StoredResponse(200, statusBody(finding.id(), FindingStatus.CORRECTED, null));
    }

    private StoredResponse acknowledge(FindingRow finding) {
        findings.markAcknowledged(finding.id());
        return new StoredResponse(200, statusBody(finding.id(), FindingStatus.ACKNOWLEDGED, null));
    }

    /** Adds the one missing line to the original journal. The only edit of a posted journal. */
    private StoredResponse appendMissingLine(FindingRow finding) {
        UUID transactionId = onlyTransaction(finding);
        List<RepairReads.Line> lines = reads.postings(transactionId);
        long gap = sum(lines, Side.DEBIT) - sum(lines, Side.CREDIT);
        if (Math.abs(gap) != finding.amountMinor()) {
            throw repairAmount();
        }
        Side shortSide = gap > 0 ? Side.CREDIT : Side.DEBIT;
        String code = lines.stream()
                .filter(line -> line.side() == shortSide)
                .map(RepairReads.Line::accountCode)
                .findFirst()
                .orElse(finding.accountCodes().get(0));
        UUID accountId = accounts.findIdsByCodes(List.of(code)).get(code);
        ledger.appendPosting(FindingType.UNBALANCED_JOURNAL, transactionId, accountId, shortSide,
                finding.amountMinor(), finding.currency());
        findings.markCorrected(finding.id(), transactionId);
        String body = statusBody(finding.id(), FindingStatus.CORRECTED, transactionId);
        // Store corr-{id} so a concurrent second apply trips the same unique key as a journal repair.
        String stored = idempotency.insert(key(finding.id()), sha256(key(finding.id())), transactionId, 200, body);
        return new StoredResponse(200, stored);
    }

    private StoredResponse journal(FindingRow finding, List<PostingLine> postings) {
        String key = key(finding.id());
        PostTransactionCommand command = new PostTransactionCommand(null, key, finding.decidedAt(), postings);
        StoredResponse stored = ledgerService.postCorrection(finding.id(), key, RequestHasher.sha256(command), command);
        findings.markCorrected(finding.id(), transactionId(stored.body()));
        return stored;
    }

    /** Debit index 0, credit index 1, for the finding's amount: the repair in source direction. */
    private static List<PostingLine> pair(FindingRow finding, boolean reversed) {
        if (finding.accountCodes().size() != 2) {
            throw new LedgerRejectedException(LedgerRejectedException.POSTING_COUNT,
                    "a pair repair needs exactly two account codes");
        }
        String debit = finding.accountCodes().get(reversed ? 1 : 0);
        String credit = finding.accountCodes().get(reversed ? 0 : 1);
        return lines(debit, credit, finding.amountMinor(), finding.currency());
    }

    private static List<PostingLine> reclass(FindingRow finding) {
        if (finding.accountCodes().size() != 2) {
            throw new LedgerRejectedException(REPAIR_NOT_READY, "more than one account is wrong; split the repair");
        }
        return pair(finding, false);
    }

    /** Overstated ledger: take the gap back out. Understated: post the rest in source direction. */
    private List<PostingLine> amountGap(FindingRow finding) {
        UUID transactionId = onlyTransaction(finding);
        long actual = sum(reads.postings(transactionId), Side.DEBIT);
        long expected = reads.sourceAmount(onlySource(finding)).orElseThrow(CorrectionService::repairAmount);
        if (Math.abs(actual - expected) != finding.amountMinor()) {
            throw repairAmount();
        }
        return pair(finding, actual > expected);
    }

    /** Reverse the later of the duplicate journals, line by line. */
    private List<PostingLine> reverseExtra(FindingRow finding) {
        List<RepairReads.Header> headers = reads.headers(evidenceIds(finding, "transactionIds"));
        if (headers.size() < 2) {
            throw repairAmount();
        }
        UUID extra = headers.get(headers.size() - 1).id();
        List<RepairReads.Line> original = reads.postings(extra);
        if (sum(original, Side.DEBIT) != finding.amountMinor()) {
            throw repairAmount();
        }
        List<PostingLine> reversal = new ArrayList<>();
        for (RepairReads.Line line : original) {
            Side flipped = line.side() == Side.DEBIT ? Side.CREDIT : Side.DEBIT;
            reversal.add(new PostingLine(line.accountCode(), flipped, line.amountMinor(), line.currency()));
        }
        return reversal;
    }

    /** Clear suspense against owner equity, on whichever side suspense nets to. */
    private List<PostingLine> clearSuspense(FindingRow finding) {
        long net = reads.postingNet(SUSPENSE_CODE);
        if (Math.abs(net) != finding.amountMinor()) {
            throw repairAmount();
        }
        return net > 0
                ? lines(SUSPENSE_OFFSET_CODE, SUSPENSE_CODE, finding.amountMinor(), finding.currency())
                : lines(SUSPENSE_CODE, SUSPENSE_OFFSET_CODE, finding.amountMinor(), finding.currency());
    }

    private static List<PostingLine> lines(String debit, String credit, long amountMinor, String currency) {
        return List.of(
                new PostingLine(debit, Side.DEBIT, amountMinor, currency),
                new PostingLine(credit, Side.CREDIT, amountMinor, currency));
    }

    private UUID onlyTransaction(FindingRow finding) {
        List<UUID> ids = evidenceIds(finding, "transactionIds");
        if (ids.isEmpty()) {
            throw repairAmount();
        }
        return ids.get(0);
    }

    private UUID onlySource(FindingRow finding) {
        List<UUID> ids = evidenceIds(finding, "sourceDocumentIds");
        if (ids.isEmpty()) {
            throw repairAmount();
        }
        return ids.get(0);
    }

    private List<UUID> evidenceIds(FindingRow finding, String field) {
        try {
            JsonNode node = json.readTree(finding.evidenceJson()).path(field);
            List<UUID> ids = new ArrayList<>();
            node.forEach(id -> ids.add(UUID.fromString(id.asText())));
            return ids;
        } catch (JsonProcessingException | IllegalArgumentException ex) {
            throw repairAmount();
        }
    }

    private UUID transactionId(String body) {
        try {
            return UUID.fromString(json.readTree(body).get("transactionId").asText());
        } catch (JsonProcessingException ex) {
            throw new IllegalStateException("stored correction body is not JSON", ex);
        }
    }

    private static long sum(List<RepairReads.Line> lines, Side side) {
        return lines.stream().filter(line -> line.side() == side).mapToLong(RepairReads.Line::amountMinor).sum();
    }

    private static FindingGateException repairAmount() {
        return new FindingGateException(FindingGateException.REPAIR_AMOUNT, "repair amount does not match the journal");
    }

    static String statusBody(UUID findingId, FindingStatus status, UUID correctionTransactionId) {
        return "{\"findingId\":" + JsonText.quote(findingId.toString())
                + ",\"status\":" + JsonText.quote(status.name())
                + ",\"correctionTransactionId\":"
                + (correctionTransactionId == null ? "null" : JsonText.quote(correctionTransactionId.toString()))
                + "}";
    }

    private static String sha256(String value) {
        try {
            return HexFormat.of().formatHex(
                    MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException ex) {
            throw new IllegalStateException(ex);
        }
    }
}
