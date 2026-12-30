import React from 'react';
import { Globe, Moon, Sun } from 'lucide-react';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useI18n } from '@/context/I18nContext';
import { useNavigate } from 'react-router-dom';
import { Button } from '@nekazari/ui-kit';
import { useTheme } from '@/context/ThemeContext';

interface Props {
  isScrolled: boolean;
  language: string;
  supportedLanguages: Record<string, string>;
  showLanguageMenu: boolean;
  setShowLanguageMenu: (v: boolean) => void;
  onLanguageChange: (lang: string) => void;
}

export const HeroTopBar: React.FC<Props> = ({
  isScrolled,
  language,
  supportedLanguages,
  showLanguageMenu,
  setShowLanguageMenu,
  onLanguageChange,
}) => {
  const { login, isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const { t } = useI18n();
  const { resolvedTheme, toggleTheme } = useTheme();
  const themeLabel = resolvedTheme === 'dark' ? t('theme.dark') : t('theme.light');

  const handleLogin = async () => {
    if (isAuthenticated) {
      navigate('/dashboard');
      return;
    }
    try {
      await login(true);
    } catch {
      const { getConfig } = await import('@/config/environment');
      const config = getConfig();
      const keycloakUrl = `${config.keycloak.url}/realms/${config.keycloak.realm}/protocol/openid-connect/auth`;
      const params = new URLSearchParams({
        client_id: config.keycloak.clientId,
        redirect_uri: `${window.location.origin}/dashboard`,
        response_type: 'code',
        scope: 'openid',
        prompt: 'login',
      });
      window.location.href = `${keycloakUrl}?${params.toString()}`;
    }
  };

  // Over the video everything is white; once the bar has its own background it takes the theme colours.
  const onVideo = !isScrolled;
  const control = onVideo
    ? 'bg-transparent text-white hover:bg-white/15 hover:text-white'
    : 'bg-transparent text-nkz-text-primary hover:bg-nkz-surface-sunken hover:text-nkz-text-primary';
  const bg = isScrolled ? 'bg-nkz-surface/90 backdrop-blur-md border-b border-nkz-border' : 'bg-transparent';
  const whiteLogo = onVideo || resolvedTheme === 'dark';

  return (
    <nav
      className={`fixed top-0 left-0 right-0 z-50 transition-all duration-300 ${bg}`}
      style={{ padding: '1.25rem 2rem' }}
    >
      <div className="max-w-[1200px] mx-auto flex items-center justify-between">
        <img
          src="/logo.svg"
          alt="NKZ"
          className={`h-6 w-auto transition-all duration-300 ${whiteLogo ? 'brightness-0 invert' : ''}`}
        />
        <div className="flex items-center gap-2">
          <div className="relative">
            <Button
              variant="ghost"
              type="button"
              onClick={() => setShowLanguageMenu(!showLanguageMenu)}
              className={`inline-flex items-center gap-1.5 px-3 py-1.5 text-sm font-medium rounded-md transition-colors ${control}`}
            >
              <Globe className="h-4 w-4" />
              {supportedLanguages[language] || 'ES'}
            </Button>
            {showLanguageMenu && (
              <>
                <div className="absolute right-0 mt-2 w-40 rounded-lg shadow-lg bg-nkz-surface border border-nkz-border z-20 overflow-hidden">
                  {Object.entries(supportedLanguages).map(([code, name]) => (
                    <Button variant="ghost"
                      key={code}
                      onClick={() => onLanguageChange(code)}
                      className={`block w-full text-left px-4 py-2 text-sm transition-colors ${
                        language === code
                          ? 'bg-nkz-accent-soft text-nkz-accent-strong font-medium'
                          : 'text-nkz-text-primary hover:bg-nkz-surface-sunken'
                      }`}
                    >
                      {name as string}
                    </Button>
                  ))}
                </div>
                <div className="fixed inset-0 z-10" onClick={() => setShowLanguageMenu(false)} />
              </>
            )}
          </div>
          <Button
            variant="ghost"
            type="button"
            onClick={toggleTheme}
            aria-label={t('theme.toggle_aria', { label: themeLabel })}
            title={t('theme.current_title', { label: themeLabel })}
            className={`px-2 rounded-md transition-colors ${control}`}
          >
            {resolvedTheme === 'dark' ? <Moon className="h-4 w-4" /> : <Sun className="h-4 w-4" />}
          </Button>
          <Button
            variant="ghost"
            onClick={handleLogin}
            className={`text-sm font-medium transition-colors duration-300 ${control}`}
          >
            {t('landing_v2.sign_in')}
          </Button>
        </div>
      </div>
    </nav>
  );
};
