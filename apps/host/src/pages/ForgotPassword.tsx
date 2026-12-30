// =============================================================================
// Forgot Password Page - Recuperación de Contraseña
// =============================================================================

import { looksLikeEmail } from '@/utils/emailForm';
import React, { useState } from 'react';
import { useNavigate, Link } from 'react-router-dom';
import { useI18n } from '@/context/I18nContext';
import api from '@/services/api';
import { Mail, ArrowLeft, CheckCircle, AlertCircle, Loader2 } from 'lucide-react';
import { Button, Input } from '@nekazari/ui-kit';

/* eslint-disable @typescript-eslint/no-explicit-any */
export const ForgotPassword: React.FC = () => {
  const navigate = useNavigate();
  const { t } = useI18n();
  const [email, setEmail] = useState('');
  const [loading, setLoading] = useState(false);
  const [success, setSuccess] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    
    if (!email.trim()) {
      setError(t('forgot_password.email_required'));
      return;
    }
    if (!looksLikeEmail(email)) {
      setError(t('auth.email_invalid'));
      return;
    }

    setLoading(true);
    setError(null);
    setSuccess(false);

    try {
      const response = await api.post('/webhook/forgot-password', {
        email: email.toLowerCase().trim()
      });

      if (response.data.success) {
        setSuccess(true);
        // Redirect to login after 3 seconds
        setTimeout(() => {
          navigate('/login');
        }, 3000);
      } else {
        setError(t('forgot_password.error'));
      }
    } catch (err: any) {
      // Even if user doesn't exist, show success (security best practice)
      if (err.response?.status === 200 || err.response?.data?.success) {
        setSuccess(true);
        setTimeout(() => {
          navigate('/login');
        }, 3000);
      } else {
        // One fixed sentence whatever the answer: nothing here may tell whether an account exists.
        setError(t('forgot_password.error'));
      }
    } finally {
      setLoading(false);
    }
  };

  if (success) {
    return (
      <div className="min-h-screen bg-nkz-bg-secondary bg-gradient-to-br from-nkz-accent-soft/30 to-nkz-accent-soft/10 flex items-center justify-center p-4">
        <div className="max-w-md w-full bg-nkz-surface rounded-lg shadow-xl p-8 text-center">
          <CheckCircle className="mx-auto h-16 w-16 text-nkz-success mb-4" />
          <h1 className="text-2xl font-bold text-nkz-text-primary mb-2">{t('forgot_password.email_sent')}</h1>
          <p className="text-nkz-text-secondary mb-6">
            {t('forgot_password.email_sent_message')}
          </p>
          <p className="text-sm text-nkz-muted mb-6">
            {t('forgot_password.check_spam')}
          </p>
          <Link
            to="/login"
            className="inline-block px-6 py-3 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong transition font-medium"
          >
            {t('forgot_password.back_to_login')}
          </Link>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-nkz-bg-secondary bg-gradient-to-br from-nkz-accent-soft/30 to-nkz-accent-soft/10 flex items-center justify-center p-4">
      <div className="max-w-md w-full bg-nkz-surface rounded-lg shadow-xl p-8">
        <div className="text-center mb-8">
          <div className="inline-flex items-center justify-center w-16 h-16 bg-nkz-accent-base rounded-full mb-4">
            <Mail className="w-8 h-8 text-nkz-text-on-accent" />
          </div>
          <h1 className="text-3xl font-bold text-nkz-text-primary">{t('forgot_password.title')}</h1>
          <p className="text-nkz-text-secondary mt-2">{t('forgot_password.subtitle')}</p>
        </div>

        <form onSubmit={handleSubmit} noValidate className="space-y-6">
          {error && (
            <div className="bg-nkz-danger-soft border border-nkz-danger rounded-lg p-4 flex items-start">
              <AlertCircle className="h-5 w-5 text-nkz-danger-strong mr-3 flex-shrink-0 mt-0.5" />
              <p className="text-sm text-nkz-danger-strong">{error}</p>
            </div>
          )}

          <div>
            <label htmlFor="email" className="block text-sm font-medium text-nkz-text-secondary mb-2">
              {t('forgot_password.email')}
            </label>
            <Input
              id="email"
              type="email"
              value={email}
              onChange={(e: any) => setEmail(e.target.value)}
              placeholder={t('forgot_password.email_placeholder')}
              className="w-full px-4 py-3 border border-nkz-border rounded-lg focus:ring-2 focus:ring-green-500 focus:border-transparent outline-none transition"
              required
              disabled={loading}
            />
            <p className="mt-2 text-sm text-nkz-muted">
              {t('forgot_password.email_help')}
            </p>
          </div>

          <Button
            type="submit"
            disabled={loading || !email.trim()}
            className="w-full bg-nkz-accent-base text-nkz-text-on-accent py-3 rounded-lg font-medium hover:bg-nkz-accent-strong focus:outline-none focus:ring-2 focus:ring-nkz-accent-base focus:ring-offset-2 transition disabled:opacity-50 disabled:cursor-not-allowed flex items-center justify-center gap-2"
          >
            {loading ? (
              <>
                <Loader2 className="w-5 h-5 animate-spin" />
                {t('forgot_password.sending')}
              </>
            ) : (
              <>
                <Mail className="w-5 h-5" />
                {t('forgot_password.send_link')}
              </>
            )}
          </Button>

          <div className="text-center">
            <Link
              to="/login"
              className="inline-flex items-center text-sm text-nkz-text-secondary hover:text-nkz-text-primary transition"
            >
              <ArrowLeft className="w-4 h-4 mr-2" />
              {t('forgot_password.back_to_login')}
            </Link>
          </div>
        </form>
      </div>
    </div>
  );
};

