import React from 'react';
import { useSelector } from 'react-redux';
import { ShieldAlert, Activity, Lightbulb } from 'lucide-react';

export const RiskAssessmentPanel = () => {
  const { riskAssessment, status } = useSelector((state) => state.complaint);

  const severity = riskAssessment?.severity || '';
  const sevLower = severity.toLowerCase();
  const severityBadgeStyle =
    sevLower === 'critical'
      ? { background: '#fee2e2', color: '#991b1b', border: '1px solid #fca5a5' }
      : sevLower === 'major'
      ? { background: '#fef3c7', color: '#92400e', border: '1px solid #fcd34d' }
      : sevLower === 'minor'
      ? { background: '#dcfce7', color: '#166534', border: '1px solid #86efac' }
      : { background: '#f1f5f9', color: '#475569', border: '1px solid #cbd5e1' };

  return (
    <div className="risk-card">
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: '16px', gap: '8px', flexWrap: 'wrap' }}>
        <div className="section-title" style={{ marginBottom: 0, borderBottom: 'none', paddingBottom: 0 }}>
          <ShieldAlert size={18} className="text-amber-500" />
          Risk Assessment
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
          {severity && (
            <span style={{ ...severityBadgeStyle, fontSize: '0.75rem', fontWeight: 700, padding: '3px 10px', borderRadius: '9999px' }}>
              Severity: {severity}
            </span>
          )}
          {status && (
            <span style={{ fontSize: '0.75rem', fontWeight: 600, padding: '3px 10px', borderRadius: '9999px', background: '#e0f2fe', color: '#0369a1', border: '1px solid #bae6fd' }}>
              {status}
            </span>
          )}
        </div>
      </div>

      <div className="risk-block">
        <div className="risk-title" style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
          <Activity size={15} className="text-blue-600" />
          Suggested Action
        </div>
        <div className="risk-text font-medium" style={{ color: '#0369a1', background: '#f0f9ff', padding: '10px 12px', borderRadius: '8px', border: '1px solid #bae6fd' }}>
          {riskAssessment.suggested_next_action || 'Awaiting AI complaint analysis...'}
        </div>
      </div>

      <div className="risk-block">
        <div className="risk-title">Risk Summary</div>
        <div className="risk-text">
          {riskAssessment.initial_risk_assessment || 'No risk summary generated yet.'}
        </div>
      </div>

      <div className="root-cause-banner">
        <div className="risk-title" style={{ display: 'flex', alignItems: 'center', gap: '6px', color: '#0369a1' }}>
          <Lightbulb size={15} className="text-amber-500" />
          Likely Root Cause
        </div>
        <div style={{ fontSize: '13px', fontWeight: '500', color: '#0c4a6e', marginTop: '4px', lineHeight: '1.5' }}>
          {riskAssessment.likely_root_cause || 'Root cause will be automatically predicted from complaint details.'}
        </div>
      </div>
    </div>
  );
};

export default React.memo(RiskAssessmentPanel);
