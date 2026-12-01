import React from 'react';
import { BrowserRouter as Router, Routes, Route } from 'react-router-dom';
import Welcome from './components/Welcome';
import ChatInterface from './components/ChatInterface';
import VoiceChat from './components/VoiceChat';
import History from './components/History';
import Insights from './components/Insights';
import Feedback from './components/Feedback';
import ErrorBoundary from './components/ErrorBoundary';
import { AuthProvider } from './auth/AuthProvider';
import RequireAuth from './auth/RequireAuth';
import AuthPage from './auth/AuthPage';
import ResetPassword from './auth/ResetPassword';

/** Every page that touches a person's conversations sits behind the guard. */
const guarded = (element) => <RequireAuth>{element}</RequireAuth>;

function App() {
  return (
    <ErrorBoundary>
      <Router>
        <AuthProvider>
          <div className="App">
            <Routes>
              <Route path="/login" element={<AuthPage mode="signin" />} />
              <Route path="/signup" element={<AuthPage mode="signup" />} />
              <Route path="/reset-password" element={<ResetPassword />} />

              <Route path="/" element={guarded(<Welcome />)} />
              <Route path="/chat" element={guarded(<ChatInterface />)} />
              <Route path="/voice" element={guarded(<VoiceChat />)} />
              <Route path="/history" element={guarded(<History />)} />
              <Route path="/insights" element={guarded(<Insights />)} />
              <Route path="/feedback" element={guarded(<Feedback />)} />
            </Routes>
          </div>
        </AuthProvider>
      </Router>
    </ErrorBoundary>
  );
}

export default App;
