// =============================================================================
// External API Credentials Management Component
// =============================================================================
// Manages credentials for external APIs (Sentinel Hub, AEMET, etc.)

import React, { useState, useEffect } from 'react';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useI18n } from '@/context/I18nContext';
import { useConfirm } from '@/context/ConfirmContext';
import api from '@/services/api';
import { logger } from '@/utils/logger';
import { Button, Input } from '@nekazari/ui-kit';
import { failureMessage, failureReason } from '@/utils/requestFailure';
import {

/* eslint-disable @typescript-eslint/no-explicit-any */
  Key,
  Plus,
  Edit2,
  Trash2,
  Save,
  X,
  AlertCircle,
  CheckCircle,
  ExternalLink,
  RefreshCw
} from 'lucide-react';
import { DATE, formatDate } from '@/utils/dateLocale';

interface ApiCredential {
  id: string;
  service_name: string;
  service_url: string;
  auth_type: 'api_key' | 'basic_auth' | 'bearer' | 'none';
  username?: string;
  password_encrypted?: string;
  api_key_encrypted?: string;
  additional_params?: Record<string, any>;
  description?: string;
  is_active: boolean;
  created_at: string;
  updated_at: string;
  last_used_at?: string;
}

interface ApiCredentialForm {
  service_name: string;
  service_url: string;
  auth_type: 'api_key' | 'basic_auth' | 'bearer' | 'none';
  username?: string;
  password?: string;
  api_key?: string;
  additional_params?: Record<string, any>;
  description?: string;
  is_active: boolean;
}

export const ExternalApiCredentials: React.FC = () => {
  const { user, getToken } = useAuth();
  const { t, language } = useI18n();
  const confirm = useConfirm();
  const [credentials, setCredentials] = useState<ApiCredential[]>([]);
  const [loading, setLoading] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);

  const [formData, setFormData] = useState<ApiCredentialForm>({
    service_name: '',
    service_url: '',
    auth_type: 'api_key',
    username: '',
    password: '',
    api_key: '',
    description: '',
    is_active: true,
  });

  // Check if user is PlatformAdmin or TenantAdmin
  const isPlatformAdmin = user?.roles?.includes('PlatformAdmin');
  const isTenantAdmin = user?.roles?.includes('TenantAdmin');
  const canManageCredentials = isPlatformAdmin || isTenantAdmin;

  useEffect(() => {
    if (canManageCredentials) {
      loadCredentials();
    }
  }, [canManageCredentials]);

  const loadCredentials = async () => {
    try {
      setLoading(true);
      setError(null);
      const token = getToken();
      const response = await api.get('/admin/external-api-credentials', {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });
      setCredentials(response.data.credentials || []);
    } catch (err: any) {
      setError(failureMessage(t, err, t('admin.credentials_load_error')));
      logger.error('Error loading credentials:', failureReason(err));
    } finally {
      setLoading(false);
    }
  };

  const handleCreate = () => {
    setFormData({
      service_name: '',
      service_url: '',
      auth_type: 'api_key',
      username: '',
      password: '',
      api_key: '',
      description: '',
      is_active: true,
    });
    setEditingId(null);
    setShowForm(true);
  };

  const handleEdit = (credential: ApiCredential) => {
    setFormData({
      service_name: credential.service_name,
      service_url: credential.service_url,
      auth_type: credential.auth_type,
      username: credential.username || '',
      password: '', // Don't show encrypted password
      api_key: '', // Don't show encrypted API key
      description: credential.description || '',
      is_active: credential.is_active,
      additional_params: credential.additional_params || {},
    });
    setEditingId(credential.id);
    setShowForm(true);
  };

  const handleSave = async () => {
    try {
      setError(null);
      setSuccess(null);
      const token = getToken();

      const payload: any = {
        service_name: formData.service_name,
        service_url: formData.service_url,
        auth_type: formData.auth_type,
        description: formData.description,
        is_active: formData.is_active,
        additional_params: formData.additional_params || {},
      };

      // Only include credentials if provided (for new or update)
      if (formData.auth_type === 'basic_auth') {
        if (formData.username) payload.username = formData.username;
        if (formData.password) payload.password = formData.password;
      } else if (formData.auth_type === 'api_key' || formData.auth_type === 'bearer') {
        if (formData.api_key) payload.api_key = formData.api_key;
      }

      if (editingId) {
        // Update
        await api.put(`/admin/external-api-credentials/${editingId}`, payload, {
          headers: {
            Authorization: `Bearer ${token}`,
          },
        });
        setSuccess('Credencial actualizada correctamente');
      } else {
        // Create
        await api.post('/admin/external-api-credentials', payload, {
          headers: {
            Authorization: `Bearer ${token}`,
          },
        });
        setSuccess('Credencial creada correctamente');
      }

      setShowForm(false);
      await loadCredentials();
      setTimeout(() => setSuccess(null), 3000);
    } catch (err: any) {
      setError(failureMessage(t, err, t('admin.credential_save_error'), {
        whenInvalid: t('admin.credentials_incomplete'), whenConflict: t('admin.credential_name_taken'),
      }));
      logger.error('Error saving credential:', failureReason(err));
    }
  };

  const handleDelete = async (id: string, serviceName: string) => {
    const confirmed = await confirm({
      title: serviceName,
      message: t('settings.external_apis.delete_confirm'),
      confirmLabel: t('delete'),
      cancelLabel: t('cancel'),
      tone: 'danger',
    });
    if (!confirmed) {
      return;
    }

    try {
      setError(null);
      const token = getToken();
      await api.delete(`/admin/external-api-credentials/${id}`, {
        headers: {
          Authorization: `Bearer ${token}`,
        },
      });
      setSuccess('Credencial eliminada correctamente');
      await loadCredentials();
      setTimeout(() => setSuccess(null), 3000);
    } catch (err: any) {
      setError(failureMessage(t, err, t('admin.credential_delete_error')));
      logger.error('Error deleting credential:', failureReason(err));
    }
  };

  const getAuthTypeLabel = (type: string) => {
    const labels: Record<string, string> = {
      api_key: t('settings.external_apis.api_key'),
      basic_auth: 'Usuario/Contraseña',
      bearer: t('settings.external_apis.bearer_token'),
      none: 'Sin autenticación',
    };
    return labels[type] || type;
  };

  if (!canManageCredentials) {
    return (
      <div className="bg-nkz-surface rounded-lg shadow p-6">
        <div className="text-center py-8">
          <AlertCircle className="w-12 h-12 text-nkz-danger-strong mx-auto mb-4" />
          <h3 className="text-lg font-semibold text-nkz-text-primary mb-2">
            Acceso Denegado
          </h3>
          <p className="text-nkz-text-secondary">
            Solo los administradores pueden gestionar credenciales de APIs externas.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div className="bg-nkz-surface rounded-lg shadow border border-nkz-border p-6">
      <div className="flex flex-wrap items-center justify-between gap-3 mb-6">
        <div className="flex items-center gap-3">
          <div className="w-10 h-10 bg-nkz-info-soft rounded-lg flex items-center justify-center">
            <Key className="w-5 h-5 text-nkz-info" />
          </div>
          <div>
            <h2 className="text-xl font-bold text-nkz-text-primary">{t('settings.external_apis.title')}</h2>
            <p className="text-sm text-nkz-text-secondary">
              Gestiona las credenciales para servicios externos (Sentinel Hub, AEMET, etc.)
            </p>
          </div>
        </div>
        <div className="flex gap-2">
          <Button variant="ghost"
            onClick={loadCredentials}
            disabled={loading}
            className="px-4 py-2 text-nkz-text-secondary hover:text-nkz-text-primary disabled:opacity-50"
          >
            <RefreshCw className={`w-5 h-5 ${loading ? 'animate-spin' : ''}`} />
          </Button>
          <Button
            onClick={handleCreate}
            className="px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong flex items-center gap-2"
          >
            <Plus className="w-4 h-4" />
            {t('settings.external_apis.new_credential')}
          </Button>
        </div>
      </div>

      {error && (
        <div className="mb-4 p-4 bg-nkz-danger-soft border border-nkz-danger/30 rounded-lg flex items-start gap-3">
          <AlertCircle className="w-5 h-5 text-nkz-danger-strong flex-shrink-0 mt-0.5" />
          <div>
            <p className="font-medium text-nkz-danger-strong">Error</p>
            <p className="text-sm text-nkz-danger-strong">{error}</p>
          </div>
        </div>
      )}

      {success && (
        <div className="mb-4 p-4 bg-nkz-success-soft border border-nkz-success/30 rounded-lg flex items-start gap-3">
          <CheckCircle className="w-5 h-5 text-nkz-success flex-shrink-0 mt-0.5" />
          <div>
            <p className="font-medium text-nkz-success-strong">Éxito</p>
            <p className="text-sm text-nkz-success-strong">{success}</p>
          </div>
        </div>
      )}

      {showForm && (
        <div className="mb-6 p-6 border border-nkz-border rounded-lg bg-nkz-bg-secondary">
          <div className="flex items-center justify-between mb-4">
            <h3 className="text-lg font-semibold text-nkz-text-primary">
              {editingId ? t('settings.external_apis.edit_credential') : t('settings.external_apis.new_credential')}
            </h3>
            <Button variant="ghost"
              onClick={() => setShowForm(false)}
              className="text-nkz-muted hover:text-nkz-text-secondary"
            >
              <X className="w-5 h-5" />
            </Button>
          </div>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <div>
              <label className="block text-sm font-medium text-nkz-text-secondary mb-1">
                {t('settings.external_apis.service_name')} *
              </label>
              <Input
                type="text"
                value={formData.service_name}
                onChange={(e: any) => setFormData({ ...formData, service_name: e.target.value })}
                placeholder="sentinel-hub, aemet, catastro"
                className="w-full px-3 py-2 border border-nkz-border rounded-lg focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
                required
              />
              <p className="text-xs text-nkz-muted mt-1">
                Identificador único (ej: sentinel-hub, aemet)
              </p>
            </div>

            <div>
              <label className="block text-sm font-medium text-nkz-text-secondary mb-1">
                {t('settings.external_apis.service_url')} *
              </label>
              <Input
                type="url"
                value={formData.service_url}
                onChange={(e: any) => setFormData({ ...formData, service_url: e.target.value })}
                placeholder="https://services.sentinel-hub.com"
                className="w-full px-3 py-2 border border-nkz-border rounded-lg focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
                required
              />
              <p className="text-xs text-nkz-muted mt-1">
                {t('settings.external_apis.service_url_hint')}
              </p>
            </div>

            <div>
              <label className="block text-sm font-medium text-nkz-text-secondary mb-1">
                {t('settings.external_apis.auth_type')} *
              </label>
              <select
                value={formData.auth_type}
                onChange={(e: any) => setFormData({ ...formData, auth_type: e.target.value as any })}
                className="w-full px-3 py-2 border border-nkz-border rounded-lg bg-nkz-surface text-nkz-text-primary focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
              >
                <option value="none">Sin autenticación</option>
                <option value="api_key">API Key</option>
                <option value="bearer">Bearer Token</option>
                <option value="basic_auth">Usuario/Contraseña</option>
              </select>
            </div>

            {formData.auth_type === 'basic_auth' && (
              <>
                <div>
                  <label className="block text-sm font-medium text-nkz-text-secondary mb-1">
                    Usuario *
                  </label>
                  <Input
                    type="text"
                    value={formData.username || ''}
                    onChange={(e: any) => setFormData({ ...formData, username: e.target.value })}
                    placeholder="usuario"
                    className="w-full px-3 py-2 border border-nkz-border rounded-lg focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
                  />
                </div>
                <div>
                  <label className="block text-sm font-medium text-nkz-text-secondary mb-1">
                    Contraseña *
                  </label>
                  <Input
                    type="password"
                    value={formData.password || ''}
                    onChange={(e: any) => setFormData({ ...formData, password: e.target.value })}
                    placeholder="••••••••"
                    className="w-full px-3 py-2 border border-nkz-border rounded-lg focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
                  />
                  <p className="text-xs text-nkz-muted mt-1">
                    {editingId ? 'Dejar vacío para no cambiar' : 'Obligatorio para nuevo'}
                  </p>
                </div>
              </>
            )}

            {(formData.auth_type === 'api_key' || formData.auth_type === 'bearer') && (
              <div>
                <label className="block text-sm font-medium text-nkz-text-secondary mb-1">
                  {formData.auth_type === 'api_key' ? t('settings.external_apis.api_key') : t('settings.external_apis.bearer_token')} *
                </label>
                <Input
                  type="password"
                  value={formData.api_key || ''}
                  onChange={(e: any) => setFormData({ ...formData, api_key: e.target.value })}
                  placeholder="••••••••"
                  className="w-full px-3 py-2 border border-nkz-border rounded-lg focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
                />
                <p className="text-xs text-nkz-muted mt-1">
                  {editingId ? 'Dejar vacío para no cambiar' : 'Obligatorio para nuevo'}
                </p>
              </div>
            )}

            <div className="md:col-span-2">
              <label className="block text-sm font-medium text-nkz-text-secondary mb-1">
                Descripción
              </label>
              <textarea
                value={formData.description || ''}
                onChange={(e: any) => setFormData({ ...formData, description: e.target.value })}
                placeholder={t('settings.external_apis.description_placeholder')}
                rows={3}
                className="w-full px-3 py-2 border border-nkz-border rounded-lg bg-nkz-surface text-nkz-text-primary focus:ring-2 focus:ring-nkz-accent-base focus:border-transparent"
              />
            </div>

            <div className="md:col-span-2 flex items-center gap-2">
              <Input
                type="checkbox"
                id="is_active"
                checked={formData.is_active}
                onChange={(e: any) => setFormData({ ...formData, is_active: e.target.checked })}
                className="w-4 h-4 text-nkz-info border-nkz-border rounded focus:ring-nkz-accent-base"
              />
              <label htmlFor="is_active" className="text-sm text-nkz-text-secondary">
                {t('settings.external_apis.active')}
              </label>
            </div>
          </div>

          <div className="flex justify-end gap-2 mt-4">
            <Button
              onClick={() => setShowForm(false)}
              className="px-4 py-2 text-nkz-text-secondary bg-nkz-bg-secondary rounded-lg hover:bg-nkz-border"
            >
              Cancelar
            </Button>
            <Button
              onClick={handleSave}
              className="px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong flex items-center gap-2"
            >
              <Save className="w-4 h-4" />
              Guardar
            </Button>
          </div>
        </div>
      )}

      {loading && !showForm ? (
        <div className="text-center py-8">
          <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-nkz-accent-base mx-auto"></div>
          <p className="text-nkz-text-secondary mt-2">Cargando credenciales...</p>
        </div>
      ) : credentials.length === 0 ? (
        <div className="text-center py-8">
          <Key className="w-12 h-12 text-nkz-muted mx-auto mb-4" />
          <p className="text-nkz-text-secondary">No hay credenciales configuradas</p>
          <Button
            onClick={handleCreate}
            className="mt-4 px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-lg hover:bg-nkz-accent-strong"
          >
            Crear Primera Credencial
          </Button>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="min-w-full divide-y divide-nkz-border">
            <thead className="bg-nkz-bg-secondary">
              <tr>
                <th className="px-6 py-3 text-left text-xs font-medium text-nkz-muted uppercase tracking-wider">
                  Servicio
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-nkz-muted uppercase tracking-wider">
                  URL
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-nkz-muted uppercase tracking-wider">
                  Autenticación
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-nkz-muted uppercase tracking-wider">
                  Estado
                </th>
                <th className="px-6 py-3 text-left text-xs font-medium text-nkz-muted uppercase tracking-wider">
                  Último Uso
                </th>
                <th className="px-6 py-3 text-right text-xs font-medium text-nkz-muted uppercase tracking-wider">
                  Acciones
                </th>
              </tr>
            </thead>
            <tbody className="bg-nkz-surface divide-y divide-nkz-border">
              {credentials.map((credential) => (
                <tr key={credential.id} className="hover:bg-nkz-bg-secondary">
                  <td className="px-6 py-4 whitespace-nowrap">
                    <div className="flex items-center">
                      <Key className="w-4 h-4 text-nkz-muted mr-2" />
                      <div>
                        <div className="text-sm font-medium text-nkz-text-primary">
                          {credential.service_name}
                        </div>
                        {credential.description && (
                          <div className="text-xs text-nkz-muted">{credential.description}</div>
                        )}
                      </div>
                    </div>
                  </td>
                  <td className="px-6 py-4">
                    <div className="text-sm text-nkz-text-primary max-w-xs truncate">
                      {credential.service_url}
                    </div>
                    <a
                      href={credential.service_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="text-xs text-nkz-info hover:text-nkz-info flex items-center gap-1"
                    >
                      Abrir <ExternalLink className="w-3 h-3" />
                    </a>
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap">
                    <span className="px-2 py-1 text-xs font-medium rounded-full bg-nkz-info-soft text-nkz-info-strong">
                      {getAuthTypeLabel(credential.auth_type)}
                    </span>
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap">
                    {credential.is_active ? (
                      <span className="px-2 py-1 text-xs font-medium rounded-full bg-nkz-success-soft text-nkz-success-strong">
                        Activo
                      </span>
                    ) : (
                      <span className="px-2 py-1 text-xs font-medium rounded-full bg-nkz-bg-secondary text-nkz-text-primary">
                        Inactivo
                      </span>
                    )}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-sm text-nkz-muted">
                    {credential.last_used_at
                      ? formatDate(credential.last_used_at, language, DATE)
                      : 'Nunca'}
                  </td>
                  <td className="px-6 py-4 whitespace-nowrap text-right text-sm font-medium">
                    <div className="flex justify-end gap-2">
                      <Button variant="ghost"
                        onClick={() => handleEdit(credential)}
                        className="text-nkz-info hover:text-nkz-info"
                        title={t('edit')}
                      >
                        <Edit2 className="w-4 h-4" />
                      </Button>
                      <Button variant="ghost"
                        onClick={() => handleDelete(credential.id, credential.service_name)}
                        className="text-nkz-danger-strong hover:text-nkz-danger"
                        title={t('delete')}
                      >
                        <Trash2 className="w-4 h-4" />
                      </Button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
};

