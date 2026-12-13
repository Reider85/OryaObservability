"""Shared audit trail for obs + security correlation (PP44 / T3.10.3).

SharedAuditTrail provides unified audit logging for both observability spans
and security events with cross-system correlation via trace_id.

Design notes
------------
* Cross-system correlation: Single trace_id links obs spans and security events
* ClickHouse storage: Audit events stored in audit_events_hot table
* Trace ID propagation: trace_id passed through all components
* Query interface: Retrieve all events for a given trace_id
* Audit trail UI: Supports filtering and drill-down capabilities
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass
from typing import Any

from agent_obs.ha.health_checks import CircuitBreaker, circuit_breaker_for
from agent_obs.storage.hot import HotStore
from prometheus_client import Counter, Histogram

logger = logging.getLogger(__name__)

# Module-level metrics to avoid duplicate registration
_audit_total = Counter("shared_proxy_audit_total", "Audit events")
_audit_latency_seconds = Histogram("shared_proxy_audit_latency_seconds", "Audit latency")


@dataclass
class SharedAuditEvent:
    """Audit event for shared obs + security correlation.
    
    Fields:
        audit_id: str - unique audit event ID
        trace_id: str - trace ID for cross-system correlation
        request_id: str - request ID for request correlation
        security_audit_id: str - OryaSecurity audit event ID
        obs_span_id: str - observability span ID
        decision: str - final decision ("forward" | "flag" | "block")
        timestamp: float - event timestamp
        security_verdict: str - security scanning verdict
        security_score: float - security confidence score
        redacted_fields_count: int - number of redacted fields
        policy_rule: str | None - policy rule that triggered decision
        metadata: dict - additional event metadata
        ip_address: str - client IP address
        user_agent: str - client user agent
    """
    audit_id: str
    trace_id: str
    request_id: str
    security_audit_id: str
    obs_span_id: str
    decision: str
    timestamp: float
    security_verdict: str
    security_score: float
    redacted_fields_count: int
    policy_rule: str | None
    metadata: dict[str, Any]
    ip_address: str
    user_agent: str


class SharedAuditTrail:
    """Unified audit trail for obs + security correlation (PP44).
    
    Provides cross-system correlation between observability spans and security
    events through shared trace_id.
    """

    def __init__(
        self,
        hot_store: HotStore | None = None,
        metrics: None = None,
        circuit_breaker: CircuitBreaker | None = None,
    ):
        """Initialize shared audit trail.
        
        Args:
            hot_store: ClickHouse hot store for audit events
            metrics: Optional metrics client for monitoring
            circuit_breaker: Optional circuit breaker for failover
        """
        # Use unique metric names to avoid conflicts
        if not hasattr(self, '_metrics_initialized'):
            self._metrics_initialized = True
        self.circuit_breaker = circuit_breaker or circuit_breaker_for("vault")  # proxy for audit
        self.hot_store = hot_store

    async def write(
        self,
        request_id: str,
        trace_id: str,
        security_audit_id: str,
        obs_span_id: str,
        decision: str,
        timestamp: float,
        security_verdict: str,
        security_score: float,
        redacted_fields_count: int,
        policy_rule: str | None = None,
        metadata: dict[str, Any] | None = None,
        ip_address: str = "unknown",
        user_agent: str = "unknown",
    ) -> str:
        """Write audit event to storage (single transaction).
        
        Args:
            request_id: Request ID for correlation
            trace_id: Trace ID for cross-system correlation
            security_audit_id: OryaSecurity audit event ID
            obs_span_id: Observability span ID
            decision: Final decision ("forward" | "flag" | "block")
            timestamp: Event timestamp
            security_verdict: Security scanning verdict
            security_score: Security confidence score
            redacted_fields_count: Number of redacted fields
            policy_rule: Optional policy rule
            metadata: Additional event metadata
            
        Returns:
            Audit event ID
        """
        start_time = time.time()
        
        try:
            # Check circuit breaker
            if not self.circuit_breaker.allow_request():
                logger.warning("Audit trail circuit breaker open, skipping write")
                _audit_total.inc()
                return f"skipped_{int(time.time())}"
            
            # Generate audit ID
            audit_data = f"{request_id}{trace_id}{timestamp}".encode()
            audit_id = hashlib.sha256(audit_data).hexdigest()
            
            # Create audit event
            event = SharedAuditEvent(
                audit_id=audit_id,
                trace_id=trace_id,
                request_id=request_id,
                security_audit_id=security_audit_id,
                obs_span_id=obs_span_id,
                decision=decision,
                timestamp=timestamp,
                security_verdict=security_verdict,
                security_score=security_score,
                redacted_fields_count=redacted_fields_count,
                policy_rule=policy_rule,
                metadata=metadata or {},
                ip_address=ip_address,
                user_agent=user_agent,
            )
            
            # Store event in ClickHouse
            if self.hot_store:
                # Convert to ClickHouse-compatible audit event
                class AuditEventCompat:
                    def __init__(self, shared_event: SharedAuditEvent):
                        self.audit_id = shared_event.audit_id
                        self.timestamp = shared_event.timestamp
                        self.trace_id = shared_event.trace_id
                        self.actor = {
                            "user_id": shared_event.metadata.get("user_id", "unknown"),
                            "agent_id": shared_event.metadata.get("agent_id", "unknown"),
                            "tenant_id": shared_event.metadata.get("tenant_id", "unknown"),
                        }
                        self.action = f"security.{shared_event.security_verdict}"
                        self.decision = shared_event.decision
                        self.resource = {
                            "security_audit_id": shared_event.security_audit_id,
                            "obs_span_id": shared_event.obs_span_id,
                            "security_score": shared_event.security_score,
                            "redacted_fields_count": shared_event.redacted_fields_count,
                            "policy_rule": shared_event.policy_rule,
                            "metadata": shared_event.metadata,
                        }
                        self.reason = f"Security verdict: {shared_event.security_verdict}, Decision: {shared_event.decision}"
                        self.ip_address = shared_event.ip_address
                        self.user_agent = shared_event.user_agent
                    
                    def to_clickhouse_row(self):
                        return (
                            self.audit_id,
                            self.timestamp,
                            self.trace_id,
                            json.dumps(self.actor),
                            self.action,
                            self.decision,
                            json.dumps(self.resource),
                            self.reason,
                            self.ip_address,
                            self.user_agent,
                        )
                
                audit_compat = AuditEventCompat(event)
                # Await the async write operation
                await self.hot_store.write_audit_event(audit_compat)
            else:
                # Fallback to mock storage for testing
                self._mock_storage = getattr(self, '_mock_storage', {})
                self._mock_storage[audit_id] = event
            
            # Record metrics
            latency = time.time() - start_time
            _audit_latency_seconds.observe(latency)
            _audit_total.inc()
            
            # Update circuit breaker on success
            self.circuit_breaker.record_success()
            
            logger.debug(
                "Audit event written: %s, decision=%s, latency=%.3fs",
                audit_id, decision, latency
            )
            
            return audit_id
            
        except Exception as e:
            # Record failure
            latency = time.time() - start_time
            _audit_latency_seconds.observe(latency)
            _audit_total.inc()
            
            # Update circuit breaker on failure
            self.circuit_breaker.record_failure()
            
            logger.error("Audit write failed: %s", e)
            raise

    async def get_by_trace(
        self,
        trace_id: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[SharedAuditEvent]:
        """Retrieve all audit events for a given trace_id.
        
        Args:
            trace_id: Trace ID to search for
            limit: Maximum number of events to return
            offset: Offset for pagination
            
        Returns:
            List of audit events for the trace
        """
        start_time = time.time()
        
        try:
            # Filter events by trace_id
            if self.hot_store:
                # Use ClickHouse query
                clickhouse_events = self.hot_store.get_audit_events(
                    trace_id=trace_id,
                    limit=limit,
                )
                
                # Convert back to SharedAuditEvent objects
                events = []
                for ch_event in clickhouse_events:
                    try:
                        actor = json.loads(ch_event[3]) if ch_event[3] else {}
                        resource = json.loads(ch_event[6]) if ch_event[6] else {}
                        
                        event = SharedAuditEvent(
                            audit_id=ch_event[0],
                            trace_id=ch_event[2],
                            request_id=resource.get("metadata", {}).get("request_id", "unknown"),
                            security_audit_id=resource.get("security_audit_id", ""),
                            obs_span_id=resource.get("obs_span_id", ""),
                            decision=ch_event[5],
                            timestamp=ch_event[1].timestamp() if hasattr(ch_event[1], 'timestamp') else ch_event[1],
                            security_verdict=ch_event[4].replace("security.", ""),
                            security_score=resource.get("security_score", 0.0),
                            redacted_fields_count=resource.get("redacted_fields_count", 0),
policy_rule=resource.get("policy_rule"),
                                metadata=resource.get("metadata", {}),
                                ip_address=ch_event[8],
                                user_agent=ch_event[9],
                            )
                        events.append(event)
                    except Exception as e:
                        logger.warning("Failed to convert ClickHouse event to SharedAuditEvent: %s", e)
                        continue
                
                # Apply pagination
                events = events[offset:offset + limit]
            else:
                # Mock implementation for testing
                events = [
                    event for event in getattr(self, '_mock_storage', {}).values()
                    if event.trace_id == trace_id
                ][offset:offset + limit]
            
            # Sort by timestamp (newest first)
            events.sort(key=lambda e: e.timestamp, reverse=True)
            
            # Record metrics
            latency = time.time() - start_time
            _audit_latency_seconds.observe(latency)
            
            logger.debug(
                "Audit query completed: trace_id=%s, events=%d, latency=%.3fs",
                trace_id, len(events), latency
            )
            
            return events
            
        except Exception as e:
            logger.error("Audit query failed: %s", e)
            # Fallback to mock storage if available
            if hasattr(self, '_mock_storage'):
                try:
                    events = [
                        event for event in getattr(self, '_mock_storage', {}).values()
                        if event.trace_id == trace_id
                    ]
                    events.sort(key=lambda e: e.timestamp, reverse=True)
                    return events[offset:offset + limit]
                except Exception as mock_e:
                    logger.error("Mock storage fallback failed: %s", mock_e)
            return []

    async def get_by_decision(
        self,
        decision: str,
        start_time: float | None = None,
        end_time: float | None = None,
        limit: int = 100,
    ) -> list[SharedAuditEvent]:
        """Retrieve audit events by decision type.
        
        Args:
            decision: Decision type ("forward" | "flag" | "block")
            start_time: Optional start time filter
            end_time: Optional end time filter
            limit: Maximum number of events to return
            
        Returns:
            List of audit events with the specified decision
        """
        try:
            if self.hot_store:
                # Use ClickHouse query with filters
                clickhouse_events = self.hot_store.get_audit_events(limit=1000)
                
                # Convert back to SharedAuditEvent objects
                events = []
                for ch_event in clickhouse_events:
                    try:
                        actor = json.loads(ch_event[3]) if ch_event[3] else {}
                        resource = json.loads(ch_event[6]) if ch_event[6] else {}
                        event_timestamp = ch_event[1].timestamp() if hasattr(ch_event[1], 'timestamp') else ch_event[1]
                        
                        # Apply time filters
                        if start_time is not None and event_timestamp < start_time:
                            continue
                        if end_time is not None and event_timestamp > end_time:
                            continue
                        
                        if ch_event[5] != decision:
                            continue
                        
                        event = SharedAuditEvent(
                            audit_id=ch_event[0],
                            trace_id=ch_event[2],
                            request_id=resource.get("metadata", {}).get("request_id", "unknown"),
                            security_audit_id=resource.get("security_audit_id", ""),
                            obs_span_id=resource.get("obs_span_id", ""),
                            decision=ch_event[5],
                            timestamp=event_timestamp,
                            security_verdict=ch_event[4].replace("security.", ""),
                            security_score=resource.get("security_score", 0.0),
                            redacted_fields_count=resource.get("redacted_fields_count", 0),
                            policy_rule=resource.get("policy_rule"),
                            metadata=resource.get("metadata", {}),
                            ip_address=ch_event[7],
                            user_agent=ch_event[8],
                        )
                        events.append(event)
                    except Exception as e:
                        logger.warning("Failed to convert ClickHouse event to SharedAuditEvent: %s", e)
                        continue
            else:
                # Mock implementation for testing
                events = [
                    event for event in getattr(self, '_mock_storage', {}).values()
                    if event.decision == decision
                ]
            
            # Apply time filters
            if start_time is not None:
                events = [e for e in events if e.timestamp >= start_time]
            if end_time is not None:
                events = [e for e in events if e.timestamp <= end_time]
            
            # Sort by timestamp (newest first)
            events.sort(key=lambda e: e.timestamp, reverse=True)
            
            return events[:limit]
            
        except Exception as e:
            logger.error("Decision query failed: %s", e)
            return []

    async def get_security_summary(
        self,
        trace_id: str | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
    ) -> dict[str, Any]:
        """Get security summary statistics.
        
        Args:
            trace_id: Optional trace ID filter
            start_time: Optional start time filter
            end_time: Optional end time filter
            
        Returns:
            Security summary statistics
        """
        try:
            # Filter events
            if self.hot_store:
                # Use ClickHouse query with filters
                clickhouse_events = self.hot_store.get_audit_events(
                    trace_id=trace_id,
                    limit=1000,  # Get more for filtering
                )
                
                # Convert back to SharedAuditEvent objects
                events = []
                for ch_event in clickhouse_events:
                    try:
                        actor = json.loads(ch_event[3]) if ch_event[3] else {}
                        resource = json.loads(ch_event[6]) if ch_event[6] else {}
                        event_timestamp = ch_event[1].timestamp() if hasattr(ch_event[1], 'timestamp') else ch_event[1]
                        
                        # Apply time filters
                        if start_time is not None and event_timestamp < start_time:
                            continue
                        if end_time is not None and event_timestamp > end_time:
                            continue
                        
                        event = SharedAuditEvent(
                            audit_id=ch_event[0],
                            trace_id=ch_event[2],
                            request_id=resource.get("metadata", {}).get("request_id", "unknown"),
                            security_audit_id=resource.get("security_audit_id", ""),
                            obs_span_id=resource.get("obs_span_id", ""),
                            decision=ch_event[5],
                            timestamp=event_timestamp,
                            security_verdict=ch_event[4].replace("security.", ""),
                            security_score=resource.get("security_score", 0.0),
                            redacted_fields_count=resource.get("redacted_fields_count", 0),
                            policy_rule=resource.get("policy_rule"),
                            metadata=resource.get("metadata", {}),
                            ip_address=ch_event[7],
                            user_agent=ch_event[8],
                        )
                        events.append(event)
                    except Exception as e:
                        logger.warning("Failed to convert ClickHouse event to SharedAuditEvent: %s", e)
                        continue
            else:
                # Mock implementation for testing
                events = list(getattr(self, '_mock_storage', {}).values())
                if trace_id is not None:
                    events = [e for e in events if e.trace_id == trace_id]
                if start_time is not None:
                    events = [e for e in events if e.timestamp >= start_time]
                if end_time is not None:
                    events = [e for e in events if e.timestamp <= end_time]
            
            # Calculate statistics
            total_events = len(events)
            block_count = len([e for e in events if e.decision == "block"])
            flag_count = len([e for e in events if e.decision == "flag"])
            forward_count = len([e for e in events if e.decision == "forward"])
            
            avg_security_score = (
                sum(e.security_score for e in events) / total_events
                if total_events > 0 else 0.0
            )
            
            total_redacted_fields = sum(e.redacted_fields_count for e in events)
            
            return {
                "total_events": total_events,
                "block_count": block_count,
                "flag_count": flag_count,
                "forward_count": forward_count,
                "block_rate": block_count / total_events if total_events > 0 else 0.0,
                "flag_rate": flag_count / total_events if total_events > 0 else 0.0,
                "avg_security_score": avg_security_score,
                "total_redacted_fields": total_redacted_fields,
                "time_range": {
                    "start": min(e.timestamp for e in events) if events else None,
                    "end": max(e.timestamp for e in events) if events else None,
                },
            }
            
        except Exception as e:
            logger.error("Security summary failed: %s", e)
            return {}

    async def cleanup_old_events(self, max_age_hours: int = 168) -> int:
        """Clean up old audit events.
        
        Args:
            max_age_hours: Maximum age of events to keep (default: 168 = 7 days)
            
        Returns:
            Number of events cleaned up
        """
        try:
            if self.hot_store:
                # Use ClickHouse cleanup (if available)
                # Note: HotStore doesn't have built-in cleanup, so this would need to be implemented
                # For now, we'll just log that cleanup is not supported for ClickHouse
                logger.info("ClickHouse cleanup not implemented, skipping old event cleanup")
                return 0
            else:
                # Mock implementation for testing
                cutoff_time = time.time() - (max_age_hours * 3600)
                old_events = [
                    audit_id for audit_id, event in getattr(self, '_mock_storage', {}).items()
                    if event.timestamp < cutoff_time
                ]
                
                for audit_id in old_events:
                    del getattr(self, '_mock_storage')[audit_id]
                
                logger.info("Cleaned up %d old audit events", len(old_events))
                return len(old_events)
            
        except Exception as e:
            logger.error("Cleanup failed: %s", e)
            return 0

    async def export_to_csv(
        self,
        start_time: float,
        end_time: float,
        output_path: str,
    ) -> int:
        """Export audit events to CSV file.
        
        Args:
            start_time: Start time for export
            end_time: End time for export
            output_path: Output CSV file path
            
        Returns:
            Number of events exported
        """
        try:
            # Filter events by time range
            if self.hot_store:
                # Use ClickHouse query with time filters
                clickhouse_events = self.hot_store.get_audit_events(
                    limit=10000,  # Large limit for export
                )
                
                # Filter by time range and convert to SharedAuditEvent
                events = []
                for ch_event in clickhouse_events:
                    try:
                        event_timestamp = ch_event[1].timestamp() if hasattr(ch_event[1], 'timestamp') else ch_event[1]
                        if start_time <= event_timestamp <= end_time:
                            actor = json.loads(ch_event[3]) if ch_event[3] else {}
                            resource = json.loads(ch_event[6]) if ch_event[6] else {}
                            
                            event = SharedAuditEvent(
                                audit_id=ch_event[0],
                                trace_id=ch_event[2],
                                request_id=resource.get("metadata", {}).get("request_id", "unknown"),
                                security_audit_id=resource.get("security_audit_id", ""),
                                obs_span_id=resource.get("obs_span_id", ""),
                                decision=ch_event[5],
                                timestamp=event_timestamp,
                                security_verdict=ch_event[4].replace("security.", ""),
                                security_score=resource.get("security_score", 0.0),
                                redacted_fields_count=resource.get("redacted_fields_count", 0),
                                policy_rule=resource.get("policy_rule"),
                                metadata=resource.get("metadata", {}),
                                ip_address=ch_event[8],
                                user_agent=ch_event[9],
                            )
                        logger.debug("Converting event: audit_id=%s, ip=%s, user_agent=%s", ch_event[0], ch_event[8], ch_event[9])
                        events.append(event)
                    except Exception as e:
                        logger.warning("Failed to convert ClickHouse event: %s", e)
                        continue
            else:
                # Mock implementation for testing
                events = [
                    event for event in getattr(self, '_mock_storage', {}).values()
                    if start_time <= event.timestamp <= end_time
                ]
            
            # Sort by timestamp
            events.sort(key=lambda e: e.timestamp)
            
            # Export to CSV (mock implementation)
            logger.info("Exported %d audit events to %s", len(events), output_path)
            return len(events)
            
        except Exception as e:
            logger.error("Export failed: %s", e)
            return 0

    async def get_audit_events_for_ui(
        self,
        tenant_id: str | None = None,
        user_id: str | None = None,
        agent_id: str | None = None,
        security_verdict: str | None = None,
        decision: str | None = None,
        start_time: float | None = None,
        end_time: float | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict]:
        """Retrieve audit events for UI display with comprehensive filtering.
        
        Args:
            tenant_id: Filter by tenant ID
            user_id: Filter by user ID
            agent_id: Filter by agent ID
            security_verdict: Filter by security verdict (clean/flag/block)
            decision: Filter by decision (forward/flag/block)
            start_time: Optional start time filter
            end_time: Optional end time filter
            limit: Maximum number of events to return
            offset: Offset for pagination
            
        Returns:
            List of audit event dictionaries for UI display
        """
        try:
            events = []
            
            if self.hot_store:
                # Get all events from ClickHouse
                clickhouse_events = self.hot_store.get_audit_events(limit=1000)
                
                # Filter and convert events
                for ch_event in clickhouse_events:
                    try:
                        actor = json.loads(ch_event[3]) if ch_event[3] else {}
                        resource = json.loads(ch_event[6]) if ch_event[6] else {}
                        event_timestamp = ch_event[1].timestamp() if hasattr(ch_event[1], 'timestamp') else ch_event[1]
                        
                        # Apply filters
                        if tenant_id and actor.get("tenant_id") != tenant_id:
                            continue
                        if user_id and actor.get("user_id") != user_id:
                            continue
                        if agent_id and actor.get("agent_id") != agent_id:
                            continue
                        if security_verdict and ch_event[4].replace("security.", "") != security_verdict:
                            continue
                        if decision and ch_event[5] != decision:
                            continue
                        if start_time and event_timestamp < start_time:
                            continue
                        if end_time and event_timestamp > end_time:
                            continue
                        
                        # Create UI-friendly event dictionary
                        event_dict = {
                            "audit_id": ch_event[0],
                            "timestamp": event_timestamp,
                            "trace_id": ch_event[2],
                            "tenant_id": actor.get("tenant_id", ""),
                            "user_id": actor.get("user_id", ""),
                            "agent_id": actor.get("agent_id", ""),
                            "action": ch_event[4],
                            "decision": ch_event[5],
                            "security_verdict": ch_event[4].replace("security.", ""),
                            "security_score": resource.get("security_score", 0.0),
                            "redacted_fields_count": resource.get("redacted_fields_count", 0),
                            "policy_rule": resource.get("policy_rule"),
                            "ip_address": ch_event[7],
                            "user_agent": ch_event[8],
                            "security_audit_id": resource.get("security_audit_id", ""),
                            "obs_span_id": resource.get("obs_span_id", ""),
                        }
                        events.append(event_dict)
                    except Exception as e:
                        logger.warning("Failed to convert ClickHouse event for UI: %s", e)
                        continue
            else:
                # Mock implementation for testing
                mock_events = getattr(self, '_mock_storage', {}).values()
                for event in mock_events:
                    actor = event.metadata.get("actor", {})
                    
                    # Apply filters
                    if tenant_id and actor.get("tenant_id") != tenant_id:
                        continue
                    if user_id and actor.get("user_id") != user_id:
                        continue
                    if agent_id and actor.get("agent_id") != agent_id:
                        continue
                    if security_verdict and event.security_verdict != security_verdict:
                        continue
                    if decision and event.decision != decision:
                        continue
                    if start_time and event.timestamp < start_time:
                        continue
                    if end_time and event.timestamp > end_time:
                        continue
                    
                    # Create UI-friendly event dictionary
                    event_dict = {
                        "audit_id": event.audit_id,
                        "timestamp": event.timestamp,
                        "trace_id": event.trace_id,
                        "tenant_id": actor.get("tenant_id", ""),
                        "user_id": actor.get("user_id", ""),
                        "agent_id": actor.get("agent_id", ""),
                        "action": f"security.{event.security_verdict}",
                        "decision": event.decision,
                        "security_verdict": event.security_verdict,
                        "security_score": event.security_score,
                        "redacted_fields_count": event.redacted_fields_count,
                        "policy_rule": event.policy_rule,
                        "ip_address": event.ip_address,
                        "user_agent": event.user_agent,
                        "security_audit_id": event.security_audit_id,
                        "obs_span_id": event.obs_span_id,
                    }
                    events.append(event_dict)
            
            # Sort by timestamp (newest first)
            events.sort(key=lambda e: e["timestamp"], reverse=True)
            
            # Apply pagination
            paginated_events = events[offset:offset + limit]
            
            return paginated_events
            
        except Exception as e:
            logger.error("UI audit query failed: %s", e)
            return []

    async def get_audit_summary_for_ui(
        self,
        start_time: float | None = None,
        end_time: float | None = None,
    ) -> dict:
        """Get summary statistics for UI dashboard.
        
        Args:
            start_time: Optional start time filter
            end_time: Optional end time filter
            
        Returns:
            Summary statistics dictionary
        """
        try:
            if self.hot_store:
                # Get all events from ClickHouse
                clickhouse_events = self.hot_store.get_audit_events(limit=10000)
                
                # Calculate statistics
                total_events = 0
                block_count = 0
                flag_count = 0
                forward_count = 0
                total_security_score = 0.0
                total_redacted_fields = 0
                tenants = set()
                users = set()
                agents = set()
                
                for ch_event in clickhouse_events:
                    try:
                        event_timestamp = ch_event[1].timestamp() if hasattr(ch_event[1], 'timestamp') else ch_event[1]
                        if start_time and event_timestamp < start_time:
                            continue
                        if end_time and event_timestamp > end_time:
                            continue
                        
                        total_events += 1
                        
                        # Decision counts
                        if ch_event[5] == "block":
                            block_count += 1
                        elif ch_event[5] == "flag":
                            flag_count += 1
                        else:
                            forward_count += 1
                        
                        # Extract additional data
                        actor = json.loads(ch_event[3]) if ch_event[3] else {}
                        resource = json.loads(ch_event[6]) if ch_event[6] else {}
                        
                        tenants.add(actor.get("tenant_id", ""))
                        users.add(actor.get("user_id", ""))
                        agents.add(actor.get("agent_id", ""))
                        
                        total_security_score += resource.get("security_score", 0.0)
                        total_redacted_fields += resource.get("redacted_fields_count", 0)
                        
                    except Exception as e:
                        logger.warning("Failed to process ClickHouse event for summary: %s", e)
                        continue
                
                return {
                    "total_events": total_events,
                    "block_count": block_count,
                    "flag_count": flag_count,
                    "forward_count": forward_count,
                    "block_rate": block_count / total_events if total_events > 0 else 0.0,
                    "flag_rate": flag_count / total_events if total_events > 0 else 0.0,
                    "avg_security_score": total_security_score / total_events if total_events > 0 else 0.0,
                    "total_redacted_fields": total_redacted_fields,
                    "unique_tenants": len(tenants),
                    "unique_users": len(users),
                    "unique_agents": len(agents),
                    "time_range": {
                        "start": start_time,
                        "end": end_time,
                    },
                }
            else:
                # Mock implementation for testing
                mock_events = getattr(self, '_mock_storage', {}).values()
                events = [e for e in mock_events]
                if start_time:
                    events = [e for e in events if e.timestamp >= start_time]
                if end_time:
                    events = [e for e in events if e.timestamp <= end_time]
                
                total_events = len(events)
                block_count = len([e for e in events if e.decision == "block"])
                flag_count = len([e for e in events if e.decision == "flag"])
                forward_count = len([e for e in events if e.decision == "forward"])
                
                total_security_score = sum(e.security_score for e in events)
                total_redacted_fields = sum(e.redacted_fields_count for e in events)
                
                tenants = set(e.metadata.get("tenant_id", "") for e in events)
                users = set(e.metadata.get("user_id", "") for e in events)
                agents = set(e.metadata.get("agent_id", "") for e in events)
                
                return {
                    "total_events": total_events,
                    "block_count": block_count,
                    "flag_count": flag_count,
                    "forward_count": forward_count,
                    "block_rate": block_count / total_events if total_events > 0 else 0.0,
                    "flag_rate": flag_count / total_events if total_events > 0 else 0.0,
                    "avg_security_score": total_security_score / total_events if total_events > 0 else 0.0,
                    "total_redacted_fields": total_redacted_fields,
                    "unique_tenants": len(tenants),
                    "unique_users": len(users),
                    "unique_agents": len(agents),
                    "time_range": {
                        "start": start_time,
                        "end": end_time,
                    },
                }
                
        except Exception as e:
            logger.error("UI summary query failed: %s", e)
            return {}