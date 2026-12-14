import React, { useEffect, useState } from 'react';
import { X, FileText, ShieldAlert, Clock } from 'lucide-react';
import { fetchComplaints } from '../../api/complaintsApi';

const severityStyle = (sev) => {
  const s = (sev || '').toLowerCase();
  if (s === 'critical') return { background: '#fee2e2', color: '#991b1b', border: '1px solid #fca5a5' };
  if (s === 'major') return { background: '#fef3c7', color: '#92400e', border: '1px solid #fcd34d' };
  if (s === 'minor') return { background: '#dcfce7', color: '#166534', border: '1px solid #86efac' };
  return { background: '#f1f5f9', color: '#475569', border: '1px solid #cbd5e1' };
};

let cachedComplaints = null;

export const ComplaintsListModal = ({ isOpen, onClose, activeComplaintId, onSelectComplaint }) => {
  const [complaints, setComplaints] = useState(cachedComplaints || []);
  const [loading, setLoading] = useState(!cachedComplaints);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!isOpen) return;
    if (!cachedComplaints) setLoading(true);
    setError('');
    fetchComplaints()
      .then((data) => {
        const list = Array.isArray(data) ? data : [];
        cachedComplaints = list;
        setComplaints(list);
      })
      .catch(() => {
        if (!cachedComplaints) setError('Unable to load your saved complaints.');
      })
      .finally(() => setLoading(false));
  }, [isOpen]);

  if (!isOpen) return null;

  return (
    <div className="modal-overlay" onClick={onClose}>
      <div
        className="modal-card"
        style={{ maxWidth: '680px', width: '92%', maxHeight: '82vh', display: 'flex', flexDirection: 'column' }}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="modal-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '16px 20px', borderBottom: '1px solid #e2e8f0' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontWeight: 700, fontSize: '1rem', color: '#0f172a' }}>
            <FileText size={18} className="text-sky-600" />
            My Submitted Complaints ({complaints.length})
          </div>
          <button onClick={onClose} style={{ background: 'none', border: 'none', cursor: 'pointer', color: '#64748b' }}>
            <X size={18} />
          </button>
        </div>

        <div style={{ padding: '16px 20px', overflowY: 'auto', flex: 1, display: 'flex', flexDirection: 'column', gap: '10px' }}>
          {loading && <div style={{ color: '#64748b', textAlign: 'center', padding: '24px' }}>Loading your complaints...</div>}
          {error && <div style={{ color: '#dc2626', textAlign: 'center', padding: '16px' }}>{error}</div>}
          {!loading && !error && complaints.length === 0 && (
            <div style={{ color: '#64748b', textAlign: 'center', padding: '28px' }}>
              No complaints submitted yet. Start a chat on the right to log your first complaint!
            </div>
          )}

          {!loading && complaints.map((c) => {
            const isActive = c.id === activeComplaintId;
            return (
              <div
                key={c.id}
                onClick={() => {
                  onSelectComplaint(c.id);
                  onClose();
                }}
                style={{
                  padding: '12px 14px',
                  borderRadius: '10px',
                  border: isActive ? '2px solid #0284c7' : '1px solid #e2e8f0',
                  background: isActive ? '#f0f9ff' : '#ffffff',
                  cursor: 'pointer',
                  transition: 'all 0.15s ease',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px', marginBottom: '6px' }}>
                  <div style={{ fontWeight: 700, fontSize: '0.9rem', color: '#0f172a' }}>
                    #{c.id} — {c.product_name || 'Untitled Complaint'} {c.batch_lot_number ? `(${c.batch_lot_number})` : ''}
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
                    {c.severity && (
                      <span style={{ ...severityStyle(c.severity), fontSize: '0.72rem', fontWeight: 700, padding: '2px 8px', borderRadius: '9999px' }}>
                        <ShieldAlert size={11} style={{ display: 'inline', marginRight: '3px', verticalAlign: '-1px' }} />
                        {c.severity}
                      </span>
                    )}
                    <span style={{ fontSize: '0.72rem', fontWeight: 600, padding: '2px 8px', borderRadius: '9999px', background: '#f1f5f9', color: '#334155' }}>
                      {c.status || 'Pending Triage'}
                    </span>
                  </div>
                </div>
                <div style={{ fontSize: '0.82rem', color: '#475569', marginBottom: '6px', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {c.complaint_description || 'No description'}
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: '0.74rem', color: '#64748b' }}>
                  <span>Customer: {c.customer_name || 'N/A'} • Chats: {c.chat_messages?.length || 0}</span>
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}>
                    <Clock size={11} />
                    {c.updated_at ? new Date(c.updated_at).toLocaleString() : ''}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
};

export default ComplaintsListModal;
