package dev.mounir.ledgerpilot.api;

import dev.mounir.ledgerpilot.reconcile.ReconcileSnapshot;
import dev.mounir.ledgerpilot.reconcile.SnapshotRepository;

import org.springframework.http.MediaType;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class ReconcileController {

    private final SnapshotRepository snapshots;

    public ReconcileController(SnapshotRepository snapshots) {
        this.snapshots = snapshots;
    }

    @GetMapping(path = "/reconcile/snapshot", produces = MediaType.APPLICATION_JSON_VALUE)
    public ReconcileSnapshot snapshot() {
        return snapshots.load();
    }
}
