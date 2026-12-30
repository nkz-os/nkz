import React from 'react';
import { ArrowRight } from 'lucide-react';
import { useNavigate } from 'react-router-dom';
import { useI18n } from '@/context/I18nContext';
import { Button } from '@nekazari/ui-kit';
import { useTheme } from '@/context/ThemeContext';

const ossItems = [
  'landing_v2.opencore_oss_1',
  'landing_v2.opencore_oss_2',
  'landing_v2.opencore_oss_3',
  'landing_v2.opencore_oss_4',
  'landing_v2.opencore_oss_5',
];

const cloudItems = [
  'landing_v2.opencore_cloud_1',
  'landing_v2.opencore_cloud_2',
  'landing_v2.opencore_cloud_3',
  'landing_v2.opencore_cloud_4',
  'landing_v2.opencore_cloud_5',
];

export const OpenCoreSection: React.FC = () => {
  const { t } = useI18n();
  const navigate = useNavigate();
  const { resolvedTheme } = useTheme();

  return (
    <section className="bg-nkz-surface" style={{ padding: '8rem 2rem' }}>
      <div className="max-w-[1200px] mx-auto">
        <p className="font-mono-landing text-[13px] tracking-[0.15em] uppercase text-nkz-text-secondary mb-4">
          {t('landing_v2.opencore_eyebrow')}
        </p>
        <h2
          className="text-nkz-text-primary font-semibold mb-6 max-w-[20ch]"
          style={{
            fontFamily: 'var(--nkz-font-display)',
            fontSize: 'clamp(2rem, 4vw, 3rem)',
            lineHeight: 1.15,
            letterSpacing: '-0.02em',
          }}
        >
          {t('landing_v2.opencore_h2')}
        </h2>
        <p className="text-nkz-text-secondary text-base leading-relaxed mb-12 max-w-[64ch]">
          {t('landing_v2.opencore_intro')}
        </p>

        <div className="max-w-[1200px] mx-auto relative flex flex-col md:flex-row">
          <div className="flex-1 md:pr-16">
            <img
              src="/media/nkz-os-logo.svg"
              alt="nkz-os"
              className={`h-7 w-auto mb-5 ${resolvedTheme === 'dark' ? 'brightness-0 invert' : ''}`}
            />
            <h3
              className="text-nkz-text-primary font-semibold mb-6"
              style={{ fontFamily: 'var(--nkz-font-display)', fontSize: '22px' }}
            >
              {t('landing_v2.opencore_oss_title')}
            </h3>
            <ul className="space-y-3.5 mb-8">
              {ossItems.map((k) => (
                <li key={k} className="text-nkz-text-primary text-[15px]">
                  {t(k)}
                </li>
              ))}
            </ul>
            <a
              href="https://nkz-os.org"
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-nkz-accent-strong font-medium text-sm hover:underline group"
            >
              {t('landing_v2.opencore_oss_cta')}
              <ArrowRight className="h-4 w-4 group-hover:translate-x-0.5 transition-transform" />
            </a>
          </div>

          <div className="hidden md:block w-px bg-nkz-border self-stretch" />

          <div className="flex-1 md:pl-16 pt-8 md:pt-0 border-t md:border-t-0 border-nkz-border">
            <h3
              className="text-nkz-text-primary font-semibold mb-6"
              style={{ fontFamily: 'var(--nkz-font-display)', fontSize: '22px' }}
            >
              {t('landing_v2.opencore_cloud_title')}
            </h3>
            <ul className="space-y-3.5 mb-8">
              {cloudItems.map((k) => (
                <li key={k} className="text-nkz-text-primary text-[15px]">
                  {t(k)}
                </li>
              ))}
            </ul>
            <Button variant="ghost"
              onClick={() => navigate('/register')}
              className="inline-flex items-center gap-1.5 text-nkz-accent-strong font-medium text-sm hover:underline group"
            >
              {t('landing_v2.opencore_cloud_cta')}
              <ArrowRight className="h-4 w-4 group-hover:translate-x-0.5 transition-transform" />
            </Button>
          </div>
        </div>
      </div>
    </section>
  );
};
