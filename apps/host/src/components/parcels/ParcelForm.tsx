// =============================================================================
// Parcel Form Component - Sprint 1 & 2
// =============================================================================
// Form for parcel metadata (municipality, province, crop type, etc.)

import React, { useState, useEffect } from 'react';
import type { Parcel } from '@/types';
import { calculatePolygonAreaHectares } from '@/utils/geo';
import { useNotification } from '@/hooks/useNotification';
import { Button, Input } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';

/* eslint-disable @typescript-eslint/no-explicit-any */
interface ParcelFormProps {
    initialData: Partial<Parcel> | null;
    geometry: any;
    onSave: (data: Partial<Parcel>) => void;
    onCancel: () => void;
    mode: 'create' | 'edit';
}

export const ParcelForm: React.FC<ParcelFormProps> = ({
    initialData,
    geometry,
    onSave,
    onCancel,
    mode,
}) => {
    const { showNotification } = useNotification();
    const { t } = useI18n();
    const [formData, setFormData] = useState({
        name: initialData?.name || '',
        cadastralReference: initialData?.cadastralReference || '',
        municipality: initialData?.municipality || '',
        province: initialData?.province || '',
        cropType: initialData?.cropType || '',
        notes: initialData?.notes || '',
    });

    // Update form data when initialData changes (e.g., when cadastral data is loaded)
    useEffect(() => {
        if (initialData) {
            setFormData(prev => ({
                ...prev,
                name: initialData.name || prev.name || '',
                cadastralReference: initialData.cadastralReference || prev.cadastralReference || '',
                municipality: initialData.municipality || prev.municipality || '',
                province: initialData.province || prev.province || '',
                cropType: initialData.cropType || prev.cropType || '',
                notes: initialData.notes || prev.notes || '',
            }));
        }
    }, [initialData]);

    const handleChange = (field: string, value: string) => {
        setFormData(prev => ({ ...prev, [field]: value }));
    };

    const handleSubmit = (e: React.FormEvent) => {
        e.preventDefault();

        // Validate required fields
        if (!formData.cropType) {
            showNotification({ type: 'error', message: t('parcel_form.crop_required') });
            return;
        }

        onSave(formData);
    };

    // Calculate area from geometry
    const calculateArea = () => {
        if (!geometry || !geometry.coordinates) return null;

        const areaHectares = calculatePolygonAreaHectares({
            type: 'Polygon',
            coordinates: geometry.coordinates
        });

        return areaHectares ? areaHectares.toString() : '0.00';
    };

    const area = calculateArea();

    return (
        <form onSubmit={handleSubmit} className="p-6">
            <h2 className="text-xl font-bold text-nkz-text-primary mb-6">
                {mode === 'create' ? t('parcel_form.title_create') : t('parcel_form.title_edit')}
            </h2>

            {/* Name */}
            <div className="mb-4">
                <label className="block text-sm font-medium text-nkz-text-secondary mb-2">
                    {t('parcel_form.name')} <span className="text-nkz-danger-strong">*</span>
                </label>
                <Input
                    type="text"
                    value={formData.name || ''}
                    onChange={(e: any) => handleChange('name', e.target.value)}
                    className="w-full px-3 py-2 border border-nkz-border rounded-md focus:outline-none focus:ring-2 focus:ring-green-500"
                    placeholder={formData.cadastralReference || t('parcel_form.name_placeholder')}
                    required
                />
            </div>

            {/* Cadastral Reference - Show if provided */}
            {formData.cadastralReference && (
                <div className="mb-4">
                    <label className="block text-sm font-medium text-nkz-text-secondary mb-2">
                        {t('parcel_form.cadastral_reference')}
                    </label>
                    <Input
                        type="text"
                        value={formData.cadastralReference}
                        readOnly
                        className="w-full px-3 py-2 border border-nkz-border rounded-md bg-nkz-bg-secondary text-nkz-text-secondary cursor-not-allowed"
                    />
                </div>
            )}

            {/* Municipality and Province - Show if provided */}
            {(formData.municipality || formData.province) && (
                <div className="mb-4 grid grid-cols-2 gap-4">
                    {formData.municipality && (
                        <div>
                            <label className="block text-sm font-medium text-nkz-text-secondary mb-2">
                                {t('parcel_form.municipality')}
                            </label>
                            <Input
                                type="text"
                                value={formData.municipality}
                                readOnly
                                className="w-full px-3 py-2 border border-nkz-border rounded-md bg-nkz-bg-secondary text-nkz-text-secondary cursor-not-allowed"
                            />
                        </div>
                    )}
                    {formData.province && (
                        <div>
                            <label className="block text-sm font-medium text-nkz-text-secondary mb-2">
                                {t('parcel_form.province')}
                            </label>
                            <Input
                                type="text"
                                value={formData.province}
                                readOnly
                                className="w-full px-3 py-2 border border-nkz-border rounded-md bg-nkz-bg-secondary text-nkz-text-secondary cursor-not-allowed"
                            />
                        </div>
                    )}
                </div>
            )}

            {/* Crop Type */}
            <div className="mb-4">
                <label className="block text-sm font-medium text-nkz-text-secondary mb-2">
                    {t('parcel_form.crop_type')} <span className="text-nkz-danger-strong">*</span>
                </label>
                <select
                    value={formData.cropType}
                    onChange={(e: any) => handleChange('cropType', e.target.value)}
                    className="w-full px-3 py-2 border border-nkz-border rounded-md focus:outline-none focus:ring-2 focus:ring-green-500"
                    required
                >
                    <option value="">{t('parcel_form.crop_select')}</option>
                    <option value="vineyard">{t('parcel_form.crop_vineyard')}</option>
                    <option value="olive">{t('parcel_form.crop_olive')}</option>
                    <option value="cereal">{t('parcel_form.crop_cereal')}</option>
                    <option value="vegetables">{t('parcel_form.crop_vegetables')}</option>
                    <option value="fruit">{t('parcel_form.crop_fruit')}</option>
                    <option value="pasture">{t('parcel_form.crop_pasture')}</option>
                    <option value="other">{t('parcel_form.crop_other')}</option>
                </select>
            </div>

            {/* Area (read-only, calculated from geometry) */}
            {geometry && (
                <div className="mb-4">
                    <label className="block text-sm font-medium text-nkz-text-secondary mb-2">
                        {t('parcel_form.area')}
                    </label>
                    <div className="px-3 py-2 bg-nkz-bg-secondary border border-nkz-border rounded-md text-nkz-text-secondary">
                        {area ? t('parcel_form.area_value', { area }) : t('parcel_form.calculating')}
                    </div>
                </div>
            )}

            {/* Notes */}
            <div className="mb-6">
                <label className="block text-sm font-medium text-nkz-text-secondary mb-2">
                    {t('parcel_form.notes')}
                    <span className="text-nkz-muted ml-1">({t('optional')})</span>
                </label>
                <textarea
                    value={formData.notes}
                    onChange={(e: any) => handleChange('notes', e.target.value)}
                    className="w-full px-3 py-2 border border-nkz-border rounded-md focus:outline-none focus:ring-2 focus:ring-green-500"
                    rows={3}
                    placeholder={t('parcel_form.notes_placeholder')}
                />
            </div>

            {/* Geometry Status */}
            <div className="mb-6">
                <div className={`p-3 rounded-md ${geometry
                    ? 'bg-nkz-success-soft border border-nkz-success/30'
                    : 'bg-nkz-warning-soft border border-nkz-warning/30'
                    }`}>
                    <div className="flex items-center">
                        {geometry ? (
                            <>
                                <svg className="h-5 w-5 text-nkz-success mr-2" fill="currentColor" viewBox="0 0 20 20">
                                    <path fillRule="evenodd" d="M10 18a8 8 0 100-16 8 8 0 000 16zm3.707-9.293a1 1 0 00-1.414-1.414L9 10.586 7.707 9.293a1 1 0 00-1.414 1.414l2 2a1 1 0 001.414 0l4-4z" clipRule="evenodd" />
                                </svg>
                                <span className="text-sm text-nkz-success-strong">{t('parcel_form.geometry_defined')}</span>
                            </>
                        ) : (
                            <>
                                <svg className="h-5 w-5 text-nkz-warning mr-2" fill="currentColor" viewBox="0 0 20 20">
                                    <path fillRule="evenodd" d="M8.257 3.099c.765-1.36 2.722-1.36 3.486 0l5.58 9.92c.75 1.334-.213 2.98-1.742 2.98H4.42c-1.53 0-2.493-1.646-1.743-2.98l5.58-9.92zM11 13a1 1 0 11-2 0 1 1 0 012 0zm-1-8a1 1 0 00-1 1v3a1 1 0 002 0V6a1 1 0 00-1-1z" clipRule="evenodd" />
                                </svg>
                                <span className="text-sm text-nkz-warning-strong">{t('parcel_form.geometry_missing')}</span>
                            </>
                        )}
                    </div>
                </div>
            </div>

            {/* Actions */}
            <div className="flex gap-3">
                <Button
                    type="submit"
                    disabled={!geometry}
                    className="flex-1 px-4 py-2 bg-nkz-accent-base text-nkz-text-on-accent rounded-md hover:bg-nkz-accent-strong disabled:bg-gray-300 disabled:cursor-not-allowed font-medium transition-colors"
                >
                    {mode === 'create' ? t('parcel_form.create') : t('parcel_form.save')}
                </Button>
                <Button
                    type="button"
                    onClick={onCancel}
                    className="px-4 py-2 bg-nkz-surface-sunken text-nkz-text-secondary rounded-md hover:bg-nkz-border font-medium transition-colors"
                >
                    {t('cancel')}
                </Button>
            </div>
        </form>
    );
};
