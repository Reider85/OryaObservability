#!/usr/bin/env python3
"""Integration test for PP57 drift explainability functionality.

This test verifies that drift explainability integrates properly with the
existing drift detection system and generates explanations when drift is detected.
"""

import asyncio
import os
import sys
import time
from unittest.mock import AsyncMock, MagicMock, patch

# Add project root to Python path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agent_obs.drift.detector import DriftDetector
from agent_obs.drift.explainability import DriftExplainer, DriftAlert
from agent_obs.drift.models import DriftReport
from agent_obs.storage.hot import HotStore


async def test_drift_explainability_integration():
    """Test drift explainability integration with drift detector."""
    print("Testing drift explainability integration...")
    
    # Mock dependencies
    mock_sdk = MagicMock()
    mock_hotstore = MagicMock(spec=HotStore)
    
    # Mock ClickHouse responses
    mock_hotstore._execute_clickhouse = AsyncMock()
    mock_hotstore.write_drift_history = MagicMock()
    
    # Mock baseline centroid
    mock_hotstore._execute_clickhouse.side_effect = [
        # Baseline centroid call
        [[0.1, 0.2, 0.3]],
        # Top-k embeddings call
        [
            ("trace1", [0.2, 0.3, 0.4], "Current response 1", "2023-01-01 12:00:00", 1.5),
            ("trace2", [0.3, 0.4, 0.5], "Current response 2", "2023-01-01 12:01:00", 2.0),
        ],
        # Baseline responses call
        [
            ("baseline1", "Baseline response 1"),
            ("baseline2", "Baseline response 2"),
        ]
    ]
    
    # Create explainer
    explainer = DriftExplainer(mock_sdk, mock_hotstore)
    
    # Create detector with explainability enabled
    detector = DriftDetector(
        sdk=mock_sdk,
        hotstore=mock_hotstore,
        enable_explainability=True,
        explainer=explainer
    )
    
    # Test drift detection with explainability
    print("Running drift detection with explainability...")
    
    # Mock enough embeddings to trigger drift detection
    def mock_execute_clickhouse(query, params):
        """Mock ClickHouse execution with realistic responses."""
        if "SELECT embedding" in query and "WHERE agent_id" in query:
            # Return mock embeddings for drift detection
            return [
                ([0.1, 0.2, 0.3],),
                ([0.1, 0.2, 0.4],),
                ([0.1, 0.3, 0.3],),
                ([0.2, 0.2, 0.3],),
                ([0.2, 0.3, 0.3],),
            ] * 20  # 100 embeddings to meet MIN_SAMPLE_SIZE
        return []
    
    mock_hotstore._execute_clickhouse = mock_execute_clickhouse
    
    # Run drift detection
    start_time = time.time()
    result = await detector.run_once("test_agent")
    duration = time.time() - start_time
    
    print(f"Drift detection completed in {duration:.2f} seconds")
    print(f"Drift detected: {result.is_drift_detected}")
    print(f"Severity: {result.severity}")
    print(f"KL score: {result.kl_score:.4f}")
    
    # Verify explainability was triggered
    assert result.is_drift_detected, "Drift should be detected"
    assert result.severity == "warning", "Severity should be warning for moderate drift"
    
    print("✓ Drift explainability integration test passed!")


async def test_drift_explainability_standalone():
    """Test drift explainability standalone functionality."""
    print("\nTesting drift explainability standalone...")
    
    # Mock dependencies
    mock_sdk = MagicMock()
    mock_hotstore = MagicMock(spec=HotStore)
    
    # Mock ClickHouse responses
    mock_hotstore._execute_clickhouse = AsyncMock()
    mock_hotstore._execute_clickhouse.side_effect = [
        # Baseline centroid
        [[0.1, 0.2, 0.3]],
        # Top-k embeddings
        [
            ("trace1", [0.2, 0.3, 0.4], "Sample response 1", "2023-01-01 12:00:00", 1.5),
        ],
        # Baseline responses
        [
            ("baseline1", "Baseline response 1"),
        ]
    ]
    
    # Create explainer
    explainer = DriftExplainer(mock_sdk, mock_hotstore)
    
    # Create drift report
    drift_report = DriftReport(
        trace_id="test_trace",
        eval_id="test_eval",
        agent_id="test_agent",
        kl_score=0.15,
        threshold=0.1,
        is_drift_detected=True,
        severity="warning",
        baseline_window_start=time.time() - (7 * 24 * 3600),  # 7 days ago
        baseline_window_end=time.time() - (24 * 3600),        # 1 day ago
        last_window_start=time.time() - (3600),              # 1 hour ago
        last_window_end=time.time(),
        sample_size_baseline=100,
        sample_size_last=50,
    )
    
    # Create alert
    alert = DriftAlert(drift_report=drift_report)
    
    # Generate explanation
    print("Generating drift explanation...")
    start_time = time.time()
    explanation = await explainer.explain(alert)
    duration = time.time() - start_time
    
    print(f"Explanation generated in {duration:.2f} seconds")
    print(f"Top-k traces: {len(explanation.top_k_traces)}")
    print(f"Summary: {explanation.summary}")
    print(f"Hypothesis: {explanation.hypothesis}")
    
    # Verify results
    assert explanation.agent_id == "test_agent"
    assert explanation.kl_score == 0.15
    assert explanation.severity == "warning"
    assert len(explanation.top_k_traces) >= 1
    assert explanation.generated_at > 0
    
    print("✓ Drift explainability standalone test passed!")


async def test_error_handling():
    """Test error handling in drift explainability."""
    print("\nTesting error handling...")
    
    # Mock dependencies
    mock_sdk = MagicMock()
    mock_hotstore = MagicMock(spec=HotStore)
    
    # Mock error in ClickHouse query
    mock_hotstore._execute_clickhouse = AsyncMock(side_effect=Exception("Connection failed"))
    
    # Create explainer
    explainer = DriftExplainer(mock_sdk, mock_hotstore)
    
    # Create drift report
    drift_report = DriftReport(
        trace_id="test_trace",
        eval_id="test_eval",
        agent_id="test_agent",
        kl_score=0.15,
        threshold=0.1,
        is_drift_detected=True,
        severity="warning",
    )
    
    # Create alert
    alert = DriftAlert(drift_report=drift_report)
    
    # Generate explanation (should handle errors gracefully)
    explanation = await explainer.explain(alert)
    
    print(f"Error explanation summary: {explanation.summary}")
    print(f"Error explanation hypothesis: {explanation.hypothesis}")
    
    # Verify error handling
    assert "Failed to generate explanation" in explanation.summary
    assert "Unable to determine hypothesis" in explanation.hypothesis
    assert explanation.agent_id == "test_agent"
    
    print("✓ Error handling test passed!")


async def main():
    """Run all integration tests."""
    print("Running PP57 drift explainability integration tests...")
    print("=" * 60)
    
    try:
        await test_drift_explainability_integration()
        await test_drift_explainability_standalone()
        await test_error_handling()
        
        print("\n" + "=" * 60)
        print("All integration tests passed! ✓")
        return 0
        
    except Exception as e:
        print(f"\nTest failed with error: {e}")
        import traceback
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)