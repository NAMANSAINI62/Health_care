import React, { useState, useEffect, useRef, useCallback, lazy, Suspense } from 'react';
import { useSelector, useDispatch } from 'react-redux';
import Header from './components/Header/Header';
import ComplaintForm from './components/ComplaintForm/ComplaintForm';
import RiskAssessmentPanel from './components/RiskAssessmentPanel/RiskAssessmentPanel';
import CopilotChat from './components/CopilotChat/CopilotChat';
import { resetForm, setComplaintState } from './redux/complaintSlice';
import { clearChat, setMessages } from './redux/chatSlice';
import { setUser, logout } from './redux/authSlice';
import { fetchComplaintById, fetchComplaints, fetchCurrentUser } from './api/complaintsApi';

const AuditLogModal = lazy(() => import('./components/AuditLogModal/AuditLogModal'));
const ComplaintsListModal = lazy(() => import('./components/ComplaintsListModal/ComplaintsListModal'));
const AuthScreen = lazy(() => import('./components/AuthScreen/AuthScreen'));
const AdminPanel = lazy(() => import('./components/AdminPanel/AdminPanel'));

function App() {
  const [isAuditModalOpen, setIsAuditModalOpen] = useState(false);
  const [isComplaintsListOpen, setIsComplaintsListOpen] = useState(false);
  const [mobileTab, setMobileTab] = useState('chat'); // 'chat' | 'form' on mobile (< 900px)
  const [rightPanelWidth, setRightPanelWidth] = useState(480);
  const [isResizing, setIsResizing] = useState(false);
  
  const dispatch = useDispatch();
  const { complaintId } = useSelector((state) => state.complaint);
  const { isAuthenticated, isCheckingAuth, user } = useSelector((state) => state.auth);
  const isQaManager = user?.role === 'qa_manager' || user?.role === 'admin';
  const leftPanelRef = useRef(null);

  const loadFullComplaint = useCallback(async (idToFetch) => {
    if (!idToFetch) return;
    try {
      const data = await fetchComplaintById(idToFetch);
      dispatch(setComplaintState({
        complaint_id: data.id,
        form_data: {
          complaint_source: data.complaint_source,
          customer_name: data.customer_name,
          product_name: data.product_name,
          product_strength: data.product_strength,
          batch_lot_number: data.batch_lot_number,
          manufacturing_date: data.manufacturing_date,
          expiry_date: data.expiry_date,
          affected_quantity: data.affected_quantity,
          complaint_category: data.complaint_category,
          complaint_description: data.complaint_description,
          originating_site_block: data.originating_site_block,
          impacted_npm: data.impacted_npm,
        },
        risk_assessment: {
          severity: data.severity,
          suggested_next_action: data.suggested_next_action,
          initial_risk_assessment: data.initial_risk_assessment,
          likely_root_cause: data.likely_root_cause,
        },
        status: data.status,
      }));

      if (data.chat_messages && data.chat_messages.length > 0) {
        const formattedMessages = data.chat_messages.map((msg) => ({
          id: msg.id.toString(),
          role: msg.role,
          content: msg.content,
          tool_used: msg.tool_used,
        }));
        dispatch(setMessages(formattedMessages));
      }
    } catch (err) {
      console.error('Error reloading complaint state:', err);
    }
  }, [dispatch]);

  // Load initial complaint ONCE on login/reload (never re-trigger when user clicks New Complaint)
  useEffect(() => {
    if (!isAuthenticated) return;
    const savedId = sessionStorage.getItem('active_complaint_id');
    if (savedId) {
      loadFullComplaint(parseInt(savedId, 10));
    } else {
      fetchComplaints()
        .then((list) => {
          if (Array.isArray(list) && list.length > 0) {
            loadFullComplaint(list[0].id);
          }
        })
        .catch((err) => console.error('Error loading user complaints:', err));
    }
  }, [isAuthenticated, loadFullComplaint]);

  // Check and verify existing user session with HttpOnly cookie
  useEffect(() => {
    fetchCurrentUser()
      .then((userData) => {
        dispatch(setUser(userData));
      })
      .catch(() => {
        dispatch(logout());
      });
  }, [dispatch]);

  const handleMouseDown = useCallback((e) => {
    e.preventDefault();
    setIsResizing(true);
  }, []);

  const handleMouseMove = useCallback((e) => {
    if (!isResizing) return;
    const newWidth = window.innerWidth - e.clientX;
    // Always keep at least 460px for the left Complaint Form so it never collapses/squishes
    const maxRightWidth = Math.min(720, Math.max(320, window.innerWidth - 460));
    const clampedWidth = Math.max(320, Math.min(newWidth, maxRightWidth));
    setRightPanelWidth(clampedWidth);
  }, [isResizing]);

  const handleMouseUp = useCallback(() => {
    setIsResizing(false);
  }, []);

  useEffect(() => {
    if (isResizing) {
      window.addEventListener('mousemove', handleMouseMove);
      window.addEventListener('mouseup', handleMouseUp);
    } else {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
    }
    return () => {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
    };
  }, [isResizing, handleMouseMove, handleMouseUp]);

  const handleNewComplaint = () => {
    sessionStorage.removeItem('active_complaint_id');
    dispatch(resetForm());
    dispatch(clearChat());
    if (leftPanelRef.current) {
      leftPanelRef.current.scrollTo({ top: 0, behavior: 'smooth' });
    }
  };

  // 1. Initial Session Verification: show sleek loader
  if (isCheckingAuth) {
    return (
      <div style={{
        minHeight: '100vh',
        width: '100vw',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        background: '#f8fafc',
        color: '#64748b',
        gap: '14px',
        fontFamily: 'Inter, -apple-system, sans-serif'
      }}>
        <div style={{
          width: '32px',
          height: '32px',
          border: '3px solid #e2e8f0',
          borderTopColor: '#0284c7',
          borderRadius: '50%',
          animation: 'spin 0.8s linear infinite'
        }} />
        <span style={{ fontSize: '0.9rem', fontWeight: 500, letterSpacing: '-0.01em' }}>
          Verifying secure session...
        </span>
      </div>
    );
  }

  // 2. Unauthenticated: Render ONLY the full-screen AuthScreen (dashboard & chat board are blocked)
  if (!isAuthenticated) {
    return (
      <Suspense fallback={null}>
        <AuthScreen />
      </Suspense>
    );
  }

  // 2B. QA Manager / Admin RBAC: Render dedicated Read-Only Complaint Dossier & Approval Console
  if (isQaManager) {
    return (
      <Suspense fallback={null}>
        <AdminPanel />
      </Suspense>
    );
  }

  // 3. Authenticated: Render the full application
  return (
    <div className="app-shell">
      <Header
        complaintId={complaintId}
        onNewComplaint={handleNewComplaint}
        onOpenAuditModal={() => setIsAuditModalOpen(true)}
        onOpenComplaintsList={() => setIsComplaintsListOpen(true)}
      />

      <div className="mobile-view-tabs" role="tablist" aria-label="Workspace view">
        <button
          type="button"
          className={`mobile-view-tab ${mobileTab === 'chat' ? 'active' : ''}`}
          onClick={() => setMobileTab('chat')}
        >
          AI Co-Pilot Chat
        </button>
        <button
          type="button"
          className={`mobile-view-tab ${mobileTab === 'form' ? 'active' : ''}`}
          onClick={() => setMobileTab('form')}
        >
          Complaint Form & Risk
        </button>
      </div>

      <main className="main-layout-resizable">
        <div
          className={`left-panel ${mobileTab === 'form' ? 'mobile-active' : 'mobile-hidden'}`}
          ref={leftPanelRef}
        >
          <ComplaintForm />
          <RiskAssessmentPanel />
        </div>

        <div
          className={`resizer-handle ${isResizing ? 'is-resizing' : ''}`}
          onMouseDown={handleMouseDown}
          title="Drag to resize left & right panels"
        >
          <div className="resizer-line" />
        </div>

        <div
          className={`right-panel-wrap ${mobileTab === 'chat' ? 'mobile-active' : 'mobile-hidden'}`}
          style={{ '--right-panel-width': `${rightPanelWidth}px` }}
        >
          <CopilotChat />
        </div>
      </main>

      <Suspense fallback={null}>
        {isAuditModalOpen && (
          <AuditLogModal
            complaintId={complaintId}
            isOpen={isAuditModalOpen}
            onClose={() => setIsAuditModalOpen(false)}
          />
        )}

        {isComplaintsListOpen && (
          <ComplaintsListModal
            isOpen={isComplaintsListOpen}
            onClose={() => setIsComplaintsListOpen(false)}
            activeComplaintId={complaintId}
            onSelectComplaint={(id) => loadFullComplaint(id)}
          />
        )}
      </Suspense>
    </div>
  );
}

export default App;
