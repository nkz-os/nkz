import React from 'react';
import { useNavigate } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import { useI18n } from '@/context/I18nContext';
import { ScrollIndicator } from './ScrollIndicator';
import { Button } from '@nekazari/ui-kit';

/* eslint-disable @typescript-eslint/no-explicit-any */
export const HeroSection: React.FC = () => {
  const { t } = useI18n();
  const navigate = useNavigate();

  return (
    <section className="relative min-h-screen flex items-end pb-24 overflow-hidden">
      <video
        autoPlay
        muted
        loop
        playsInline
        poster="/media/hero-poster.jpg"
        preload="metadata"
        className="hero-video absolute inset-0 w-full h-full object-cover"
        aria-hidden="true"
      >
        <source src="/media/hero.mp4" type="video/mp4" />
      </video>
      <div
        className="absolute inset-0 z-[1]"
        style={{
          background: 'linear-gradient(180deg, rgba(14,26,20,0.30) 0%, rgba(14,26,20,0.55) 50%, rgba(14,26,20,0.85) 100%)',
        }}
      />
      <div className="relative z-[2] max-w-[1200px] mx-auto px-8 w-full">
        <h1
          className="text-white font-semibold mb-6 max-w-[20ch]"
          style={{
            fontFamily: 'var(--nkz-font-display)',
            fontSize: 'clamp(2.25rem, 4.6vw, 4.25rem)',
            lineHeight: 1.05,
            letterSpacing: '-0.03em',
          }}
        >
          {t('landing_v2.hero_h1')}
        </h1>
        <p
          className="text-white/85 mb-10 max-w-[56ch]"
          style={{
            fontFamily: 'var(--nkz-font-display)',
            fontSize: 'clamp(1.05rem, 1.4vw, 1.25rem)',
            lineHeight: 1.5,
            fontWeight: 400,
          }}
        >
          {t('landing_v2.hero_sub')}
        </p>
        <div className="flex flex-col sm:flex-row items-start gap-4">
          <Button
            onClick={() => navigate('/register')}
            className="inline-flex items-center px-7 py-3.5 bg-nkz-accent-base text-nkz-text-on-accent font-semibold rounded-lg hover:bg-nkz-accent-strong hover:-translate-y-px transition-all duration-200"
            style={{ fontSize: '1rem' }}
          >
            {t('landing_v2.hero_cta_primary')}
          </Button>
          <a
            href={`mailto:${(window as any).__ENV__?.SALES_EMAIL || 'info@nekazari.com'}`}
            className="inline-flex items-center gap-1.5 text-white font-medium hover:underline transition-all duration-200 group"
            style={{ fontSize: '1rem' }}
          >
            {t('landing_v2.hero_cta_secondary')}
            <ArrowRight className="h-4 w-4 group-hover:translate-x-0.5 transition-transform" />
          </a>
        </div>
      </div>
      <ScrollIndicator />
    </section>
  );
};
