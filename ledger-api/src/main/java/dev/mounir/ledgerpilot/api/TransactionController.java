package dev.mounir.ledgerpilot.api;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.UUID;

import dev.mounir.ledgerpilot.idempotency.IdempotencyFacade;
import dev.mounir.ledgerpilot.idempotency.StoredResponse;
import dev.mounir.ledgerpilot.ledger.PostTransactionCommand;
import dev.mounir.ledgerpilot.ledger.TransactionNotFoundException;
import dev.mounir.ledgerpilot.ledger.TransactionQueryRepository;
import dev.mounir.ledgerpilot.ledger.TransactionView;

import jakarta.servlet.http.HttpServletResponse;

import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class TransactionController {

    private final IdempotencyFacade idempotency;
    private final TransactionQueryRepository transactions;

    public TransactionController(IdempotencyFacade idempotency, TransactionQueryRepository transactions) {
        this.idempotency = idempotency;
        this.transactions = transactions;
    }

    @GetMapping(path = "/transactions/{id}", produces = MediaType.APPLICATION_JSON_VALUE)
    public TransactionView get(@PathVariable("id") UUID id) {
        return transactions.findById(id).orElseThrow(TransactionNotFoundException::new);
    }

    @PostMapping(path = "/transactions", consumes = MediaType.APPLICATION_JSON_VALUE)
    public void post(
            @RequestHeader("Idempotency-Key") String idempotencyKey,
            @RequestBody PostTransactionCommand command,
            HttpServletResponse response) throws IOException {
        StoredResponse stored = idempotency.post(idempotencyKey, command);
        byte[] body = stored.body().getBytes(StandardCharsets.UTF_8);
        response.setStatus(stored.status());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.setContentLength(body.length);
        response.getOutputStream().write(body);
    }
}
