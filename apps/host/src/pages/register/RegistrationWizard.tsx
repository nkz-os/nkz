import React, { useState, useCallback } from 'react';
import { useNavigate } from 'react-router-dom';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useI18n } from '@/context/I18nContext';
import { StepIndicator } from './StepIndicator';
import { StepAccountDetails } from './StepAccountDetails';
import { StepVerification } from './StepVerification';
import { StepSecurity } from './StepSecurity';
import { StepSuccess } from './StepSuccess';
import { Card } from '@nekazari/ui-kit';
import axios from 'axios';
import { getConfig } from '@/config/environment';
import { failureReason, failureText } from '@/utils/requestFailure';

type Translate = (key: string, params?: Record<string, unknown>) => string;

/**
 * What failed and, when it says nothing about an account, why. On these
 * pages nobody is signed in: «not allowed» and «not found» would read as
 * a statement about an account, so they show the plain sentence alone.
 */
function plainFailure(t: Translate, error: unknown, what: string): string {
  const reason = failureReason(error);
  return reason === 'not_allowed' || reason === 'not_found' ? what : failureText(t, what, reason);
}

export interface WizardFormData {
  email: string;
  firstName: string;
  lastName: string;
  tenantName: string;
  password: string;
  confirmPassword: string;
  activationCode: string;
  otp: string;
}

export type WizardStep = 1 | 2 | 3 | 4;

export interface ActivationResponse {
  success: boolean;
  tenant_id: string;
  namespace: string;
  api_key: string;
  plan: string;
  limits: {
    max_users: number;
    max_robots: number;
    max_sensors: number;
  };
  expires_at: string;
  keycloak_user_created: boolean;
}

interface RegistrationWizardProps {
  defaultMethod?: 'otp' | 'code';
}

export const RegistrationWizard: React.FC<RegistrationWizardProps> = ({
  defaultMethod = 'otp',
}) => {
  const { login } = useAuth();
  const { t } = useI18n();
  const navigate = useNavigate();
  const config = getConfig();

  const [step, setStep] = useState<WizardStep>(1);
  // One way in per route: the emailed code on sign-up, the activation code on activation.
  const verificationMethod = defaultMethod;
  const [otpSentTo, setOtpSentTo] = useState('');
  const [formData, setFormData] = useState<WizardFormData>({
    email: '',
    firstName: '',
    lastName: '',
    tenantName: '',
    password: '',
    confirmPassword: '',
    activationCode: '',
    otp: '',
  });
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [loadingMessage, setLoadingMessage] = useState('');
  const [success, setSuccess] = useState<ActivationResponse | null>(null);

  const updateField = useCallback((field: keyof WizardFormData, value: string) => {
    setFormData(prev => ({ ...prev, [field]: value }));
    setError('');
  }, []);

  const handleStep1Next = useCallback(() => {
    setStep(2);
  }, []);

  // Both paths need the password, which is asked in the security step.
  const handleStep2Next = () => {
    setStep(3);
  };

  const handleStep3Submit = async () => {
    if (verificationMethod === 'code') {
      await handleActivationSubmit();
    } else {
      await handleOtpSubmit();
    }
  };

  const handleActivationSubmit = async () => {
    setLoading(true);
    setError('');
    setLoadingMessage(t('activation.creating_tenant') || 'Creando cuenta...');

    try {
      let codeToSend = formData.activationCode.toUpperCase().trim();
      codeToSend = codeToSend.replace(/\s+/g, '').replace(/-+/g, '-');
      if (!codeToSend.startsWith('NEK-')) {
        const cleaned = codeToSend.replace(/[^A-Z0-9]/g, '').slice(0, 12);
        if (cleaned.length >= 4) {
          codeToSend = `NEK-${cleaned.slice(0, 4)}-${cleaned.slice(4, 8)}-${cleaned.slice(8, 12)}`;
        } else {
          codeToSend = `NEK-${cleaned}`;
        }
      }

      const client = axios.create({
        baseURL: config.api.baseUrl || '',
        timeout: 120000,
        headers: { 'Content-Type': 'application/json' },
      });

      const response = await client.post('/webhook/activate', {
        code: codeToSend,
        email: formData.email.toLowerCase(),
        tenant_name: formData.tenantName,
        password: formData.password,
        first_name: formData.firstName,
        last_name: formData.lastName,
      });

      if (response.data.success) {
        setSuccess(response.data);
        setStep(4);
        setTimeout(() => login(), 3000);
      }
    } catch (err: unknown) {
      const error = err as {
        response?: { data?: { error?: string; error_code?: string } };
      };
      // What the answer carries only tells the cases apart; it is never shown.
      const said = error.response?.data?.error ?? '';
      if (error.response?.data?.error_code === 'TENANT_UNAVAILABLE') {
        setError(t('activation.tenant_unavailable'));
      } else if (error.response?.data?.error_code === 'DB_UNAVAILABLE') {
        setError(t('registration.unavailable'));
      } else if (said.includes('Invalid or expired')) {
        setError(t('activation.invalid_code'));
      } else {
        setError(plainFailure(t, err, t('activation.error_activating')));
      }
    } finally {
      setLoading(false);
      setLoadingMessage('');
    }
  };

  const handleOtpSubmit = async () => {
    setLoading(true);
    setError('');
    setLoadingMessage(t('registration.creating') || 'Creando cuenta...');

    try {
      const client = axios.create({
        baseURL: config.api.baseUrl || '',
        timeout: 120000,
        headers: { 'Content-Type': 'application/json' },
      });

      const response = await client.post('/webhook/register', {
        email: formData.email.toLowerCase(),
        organization_name: formData.tenantName,
        password: formData.password,
        first_name: formData.firstName,
        last_name: formData.lastName,
        otp: formData.otp,
      });

      if (response.data.success) {
        setSuccess(response.data);
        setStep(4);
        setTimeout(() => {
          navigate('/login', {
            state: { message: t('registration.account_created') || 'Cuenta creada con éxito. Ya puedes iniciar sesión.' },
          });
        }, 3000);
      }
    } catch (err: unknown) {
      const error = err as {
        response?: { data?: { error_code?: string }; status?: number };
      };
      const status = error.response?.status;
      if (status === 409 && error.response?.data?.error_code === 'TENANT_EXISTS') {
        setError(t('registration.org_name_taken'));
      } else if (status === 409) {
        setError(t('registration.email_exists') || 'El email ya está registrado');
      } else if (status === 401) {
        setError(t('registration.otp_invalid') || 'Código de verificación inválido o expirado.');
      } else if (status === 429) {
        setError(t('registration.rate_limit'));
      } else if (status === 403 || status === 503) {
        setError(t('registration.unavailable'));
      } else {
        setError(plainFailure(t, err, t('registration.failed')));
      }
    } finally {
      setLoading(false);
      setLoadingMessage('');
    }
  };

  const handleBack = useCallback(() => {
    if (step > 1) {
      setStep((prev) => (prev - 1) as WizardStep);
      setError('');
    }
  }, [step]);

  return (
    <div className="min-h-screen bg-nkz-surface-sunken flex flex-col items-center justify-center p-4">
      <div className="max-w-lg w-full">
        {/* Header */}
        <div className="text-center mb-6">
          <div className="inline-flex items-center justify-center w-14 h-14 bg-nkz-accent-base rounded-full mb-3">
            <span className="text-nkz-text-on-accent text-xl font-bold">NKZ</span>
          </div>
          <h1 className="text-nkz-2xl font-bold text-nkz-text-primary">
            {defaultMethod === 'code'
              ? t('activation.title') || 'Activar tu Cuenta'
              : t('activation.register_title') || 'Prueba 45 días Gratis'}
          </h1>
          <p className="text-nkz-sm text-nkz-text-secondary mt-2">
            {defaultMethod === 'code'
              ? t('activation.subtitle') || 'Introduce tu código de activación'
              : t('activation.register_subtitle') || 'Únete a Nekazari y digitaliza tu explotación hoy mismo.'}
          </p>
        </div>

        {/* Step Indicator */}
        <div className="mb-6">
          <StepIndicator currentStep={step} />
        </div>

        {/* Error Display */}
        {error && (
          <div className="mb-4 p-3 bg-nkz-danger-soft border border-nkz-danger rounded-nkz-md">
            <p className="text-nkz-sm font-medium text-nkz-danger-strong">{error}</p>
          </div>
        )}

        {/* Loading Display */}
        {loading && (
          <div className="mb-4 p-3 bg-nkz-surface-sunken border border-nkz-border rounded-nkz-md flex items-center gap-2">
            <span className="animate-spin text-nkz-accent-base">{'⟳'}</span>
            <p className="text-nkz-sm text-nkz-text-primary">
              {loadingMessage || t('activation.please_wait') || 'Procesando...'}
            </p>
          </div>
        )}

        {/* Step Content */}
        <Card padding="lg" className="shadow-nkz-md">
          {step === 1 && (
            <StepAccountDetails
              formData={formData}
              updateField={updateField}
              onNext={handleStep1Next}
              error={error}
              setError={setError}
              loading={loading}
              isCodePath={verificationMethod === 'code'}
            />
          )}
          {step === 2 && (
            <StepVerification
              formData={formData}
              updateField={updateField}
              verificationMethod={verificationMethod}
              otpSentTo={otpSentTo}
              setOtpSentTo={setOtpSentTo}
              onNext={handleStep2Next}
              onBack={handleBack}
              error={error}
              setError={setError}
              loading={loading}
              setLoading={setLoading}
            />
          )}
          {step === 3 && (
            <StepSecurity
              formData={formData}
              updateField={updateField}
              onSubmit={handleStep3Submit}
              onBack={handleBack}
              loading={loading}
            />
          )}
          {step === 4 && success && (
            <StepSuccess
              success={success}
              organizationName={formData.tenantName}
              isCodePath={verificationMethod === 'code'}
              onLogin={login}
            />
          )}
        </Card>

        {/* Footer */}
        <div className="mt-6 text-center">
          <p className="text-nkz-xs text-nkz-text-muted">
            {defaultMethod === 'code'
              ? t('activation.no_code') || "Don't have an activation code?"
              : t('activation.already_have_code') || '¿Ya tienes un código?'}{' '}
            <a
              href={defaultMethod === 'code' ? '/register' : '/activate'}
              className="text-nkz-accent-base hover:text-nkz-accent-strong font-medium"
            >
              {defaultMethod === 'code'
                ? t('activation.register_button') || 'Registrarse'
                : t('activation.activate_code_link') || 'Activar Código'}
            </a>
          </p>
        </div>
      </div>
    </div>
  );
};
