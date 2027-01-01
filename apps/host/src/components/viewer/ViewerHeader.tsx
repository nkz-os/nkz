// =============================================================================
// Viewer Header - Floating Header for UnifiedViewer
// =============================================================================
// A glassmorphism header that floats over the map in the /entities page.
// Features:
// - Nekazari logo with dropdown menu on hover; on a phone or any screen without
//   a mouse, a compact button that opens and closes the same menu when touched
// - Language selector and theme toggle on the right
// - Same navigation items as the sidebar
//
// This component replaces the solid Navigation bar in UnifiedViewer.

import { withoutHostHidden } from '@/config/hiddenModules';
import React, { useState, useRef, useEffect } from 'react';
import { Link, useNavigate, useLocation } from 'react-router-dom';
import { useAuth } from '@/context/KeycloakAuthContext';
import { useModules } from '@/context/ModuleContext';
import { useI18n } from '@/context/I18nContext';
import { moduleLabel } from '@/utils/moduleI18n';
import { LanguageSelector } from '@/components/LanguageSelector';
import { useTheme } from '@/context/ThemeContext';
import {
    CORE_NAVIGATION_ITEMS,
    ADMIN_NAVIGATION_ITEMS,
    filterNavigationItemsByRoles,
    sortNavigationItemsByPriority,
} from '@/config/navigation';
import {
    ChevronDown,
    ChevronRight,
    LogOut,
    Menu,
    Sun,
    Moon,
    Layers,
    X,
} from 'lucide-react';
import { LayersCascadeSubmenu } from '@/components/viewer/LayersCascadeSubmenu';
import { computeSubmenuSide, type SubmenuSide } from '@/components/viewer/positionFlip';
import { Button } from '@nekazari/ui-kit';
import { MENU_BY_TOUCH_QUERY, useScreenMatches } from '@/context/viewerPanels';
import { ModuleIcon } from '@/components/ModuleIcon';

// Glassmorphism styling
const surfaceStyles = {
    base: 'bg-nkz-surface border border-nkz-border shadow-lg',
    hover: 'hover:bg-nkz-surface-sunken',
};

export const ViewerHeader: React.FC = () => {
    const { user, logout, hasAnyRole: _hasAnyRole } = useAuth();
    const { modules } = useModules();
    const { t, language } = useI18n();
    const { resolvedTheme, toggleTheme } = useTheme();
    const isLight = resolvedTheme === 'light';
    const navigate = useNavigate();
    const location = useLocation();
    const [isMenuOpen, setIsMenuOpen] = useState(false);
    const byTouch = useScreenMatches(MENU_BY_TOUCH_QUERY);
    const toggleRef = useRef<HTMLDivElement>(null);
    const menuTimeoutRef = useRef<NodeJS.Timeout | null>(null);

    const [isLayersSubmenuOpen, setIsLayersSubmenuOpen] = useState(false);
    const [submenuSide, setSubmenuSide] = useState<SubmenuSide>('right');
    const layersTriggerRef = useRef<HTMLButtonElement>(null);
    const layersSubmenuTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);

    // User roles
    const userRoles = user?.roles || [];
    const isPlatformAdmin = userRoles.includes('PlatformAdmin');

    // Get navigation items
    const coreItems = sortNavigationItemsByPriority(
        filterNavigationItemsByRoles(CORE_NAVIGATION_ITEMS, userRoles, isPlatformAdmin)
    );
    const adminItems = sortNavigationItemsByPriority(
        filterNavigationItemsByRoles(ADMIN_NAVIGATION_ITEMS, userRoles, isPlatformAdmin)
    );

    // Safe modules array
    const safeModules = withoutHostHidden(modules).filter(m => m.routePath);

    // Handle menu open on hover
    const handleMouseEnter = () => {
        if (menuTimeoutRef.current) {
            clearTimeout(menuTimeoutRef.current);
            menuTimeoutRef.current = null;
        }
        setIsMenuOpen(true);
    };

    const handleMouseLeave = () => {
        menuTimeoutRef.current = setTimeout(() => {
            setIsMenuOpen(false);
            setIsLayersSubmenuOpen(false);
        }, 250);
    };

    const cancelLayersSubmenuClose = () => {
        if (layersSubmenuTimeoutRef.current) {
            clearTimeout(layersSubmenuTimeoutRef.current);
            layersSubmenuTimeoutRef.current = null;
        }
        // Hovering the submenu also counts as still being "in" the parent menu.
        if (menuTimeoutRef.current) {
            clearTimeout(menuTimeoutRef.current);
            menuTimeoutRef.current = null;
        }
    };

    const scheduleLayersSubmenuClose = () => {
        layersSubmenuTimeoutRef.current = setTimeout(() => {
            setIsLayersSubmenuOpen(false);
        }, 250);
    };

    const openLayersSubmenu = () => {
        cancelLayersSubmenuClose();
        if (layersTriggerRef.current) {
            const rect = layersTriggerRef.current.getBoundingClientRect();
            setSubmenuSide(
                computeSubmenuSide({
                    triggerRight: rect.right,
                    submenuWidth: 340,
                    viewportWidth: window.innerWidth,
                })
            );
        }
        setIsLayersSubmenuOpen(true);
    };

    // Cleanup timeouts on unmount
    useEffect(() => {
        return () => {
            if (menuTimeoutRef.current) {
                clearTimeout(menuTimeoutRef.current);
            }
            if (layersSubmenuTimeoutRef.current) {
                clearTimeout(layersSubmenuTimeoutRef.current);
            }
        };
    }, []);

    const closeMenu = () => {
        setIsMenuOpen(false);
        setIsLayersSubmenuOpen(false);
    };

    // Escape closes the menu alone, not also what the viewer does with that key.
    useEffect(() => {
        if (!byTouch || !isMenuOpen) return;
        const onKeyDown = (event: KeyboardEvent) => {
            if (event.key !== 'Escape') return;
            event.stopPropagation();
            closeMenu();
            toggleRef.current?.querySelector('button')?.focus();
        };
        document.addEventListener('keydown', onKeyDown, true);
        return () => document.removeEventListener('keydown', onKeyDown, true);
    }, [byTouch, isMenuOpen]);

    const handleLogout = () => {
        logout();
        navigate('/');
    };

    const isActive = (path: string) => {
        return location.pathname === path || location.pathname.startsWith(path + '/');
    };

    const controls = (
        <div className={`flex items-center gap-2 px-3 py-2.5 border-nkz-border ${byTouch ? 'border-b' : 'border-t'}`}>
            <Button variant="ghost"
                onClick={toggleTheme}
                className="flex items-center gap-2 px-3 py-2 rounded-lg text-sm text-nkz-text-secondary hover:bg-nkz-surface-sunken transition-colors"
            >
                {isLight ? (
                    <Sun className="w-4 h-4" />
                ) : (
                    <Moon className="w-4 h-4" />
                )}
                <span>{isLight ? t('viewer.header.theme_light') : t('viewer.header.theme_dark')}</span>
            </Button>
            <LanguageSelector variant="compact" />
        </div>
    );

    return (
        <>
            {/* Left: Logo and Navigation Menu. A touch also fires mouseenter: it must not open what the tap then closes. */}
            <div
                className={`absolute top-4 z-50 ${byTouch ? 'left-4' : 'left-6'}`}
                onMouseEnter={byTouch ? undefined : handleMouseEnter}
                onMouseLeave={byTouch ? undefined : handleMouseLeave}
            >
                {byTouch ? (
                <>
                {/* Takes the touch that closes the menu, so it does not also pick or draw on the map. */}
                {isMenuOpen && <div className="fixed inset-0" onClick={closeMenu} aria-hidden="true" data-testid="viewer-menu-outside" />}
                <div ref={toggleRef} className="relative">
                    <Button
                        type="button"
                        onClick={() => (isMenuOpen ? closeMenu() : setIsMenuOpen(true))}
                        aria-expanded={isMenuOpen}
                        aria-controls="viewer-menu"
                        aria-label={isMenuOpen ? t('closeMenu') : t('openMenu')}
                        className={`flex items-center justify-center w-12 h-12 p-0 rounded-xl text-nkz-text-primary ${surfaceStyles.base} ${surfaceStyles.hover}`}
                    >
                        {isMenuOpen ? <X className="w-6 h-6" /> : <Menu className="w-6 h-6" />}
                    </Button>
                </div>
                </>
                ) : (
                /* Logo Button: click → dashboard, hover opens menu */
                <Button
                    type="button"
                    onClick={() => {
                        setIsMenuOpen(false);
                        navigate('/dashboard');
                    }}
                    className={`flex items-center gap-2 px-4 py-2.5 rounded-xl ${surfaceStyles.base} ${surfaceStyles.hover} transition-all duration-300 group`}
                >
                    <img
                        src="/nkz-os-logo.svg"
                        alt="Nekazari"
                        className="h-7 w-auto dark:invert"
                    />
                    <ChevronDown
                        className={`w-4 h-4 text-nkz-text-muted transition-transform duration-300 ${isMenuOpen ? 'rotate-180' : ''
                            }`}
                    />
                </Button>
                )}

                {/* Dropdown Menu. By touch it scrolls inside the screen and is not there while closed. */}
                {(!byTouch || isMenuOpen) && (
                <div
                    id="viewer-menu"
                    className={`group absolute top-full left-0 mt-2 rounded-xl ${surfaceStyles.base} ${byTouch
                        ? 'w-[min(20rem,calc(100vw-2rem))] max-h-[calc(100dvh-5.5rem)] overflow-y-auto overscroll-contain'
                        : 'min-w-[320px] overflow-visible'} transition-all duration-300 origin-top-left ${isMenuOpen
                        ? 'opacity-100 scale-100 translate-y-0'
                        : 'opacity-0 scale-95 -translate-y-2 pointer-events-none'
                        }`}
                >
                    {/* User Info */}
                    <div className="px-4 py-3 border-b border-nkz-border bg-nkz-surface-sunken">
                        <div className="flex items-center gap-3">
                            <div className="w-10 h-10 rounded-full bg-gradient-to-br from-green-400 to-emerald-500 flex items-center justify-center text-white font-bold shadow-md">
                                {user?.email?.charAt(0).toUpperCase() || 'U'}
                            </div>
                            <div className="flex-1 min-w-0">
                                <p className="text-sm font-semibold text-nkz-text-primary truncate">
                                    {user?.email || t('layout.user')}
                                </p>
                                <p className="text-xs text-nkz-text-muted capitalize">
                                    {isPlatformAdmin ? t('layout.administrator') : userRoles[0] || t('layout.user')}
                                </p>
                            </div>
                        </div>
                    </div>

                    {/* By touch, at the top: the language list opens downwards and needs the room. */}
                    {byTouch && controls}

                    {/* Core Navigation */}
                    <div className="py-2">
                        <div className="px-4 py-1">
                            <span className="text-xs font-semibold text-nkz-text-muted uppercase tracking-wider">
                                {t('viewer.header.main_section')}
                            </span>
                        </div>
                        {coreItems.map((item) => {
                            const Icon = item.icon;
                            const active = isActive(item.path);
                            return (
                                <Link
                                    key={item.path}
                                    to={item.path}
                                    onClick={() => setIsMenuOpen(false)}
                                    className={`flex items-center gap-3 px-4 py-2.5 mx-2 rounded-lg transition-all ${active
                                        ? 'bg-nkz-success-soft text-nkz-success-strong'
                                        : 'text-nkz-text-secondary hover:bg-nkz-surface-sunken'
                                        }`}
                                >
                                    <Icon className={`w-5 h-5 ${active ? 'text-nkz-success-strong' : 'text-nkz-text-muted'}`} />
                                    <span className="font-medium">
                                        {t(item.label)}
                                    </span>
                                </Link>
                            );
                        })}
                    </div>

                    {/* Capas Section — cascade submenu */}
                    <div
                        className="py-2 border-t border-nkz-border relative"
                        onMouseEnter={byTouch ? undefined : openLayersSubmenu}
                        onMouseLeave={byTouch ? undefined : scheduleLayersSubmenuClose}
                    >
                        <span ref={layersTriggerRef} className="inline-flex">
                        <Button variant="ghost"
                            type="button"
                            onClick={() => {
                                if (isLayersSubmenuOpen) {
                                    setIsLayersSubmenuOpen(false);
                                } else {
                                    openLayersSubmenu();
                                }
                            }}
                            aria-haspopup="menu"
                            aria-expanded={isLayersSubmenuOpen}
                            aria-label={
                                isLayersSubmenuOpen
                                    ? t('viewer.layersSubmenuClose')
                                    : t('viewer.layersSubmenuOpen')
                            }
                            className="w-full px-4 py-2.5 flex items-center gap-3 text-nkz-text-secondary hover:bg-nkz-surface-sunken transition-all"
                        >
                            <Layers className="w-5 h-5 text-nkz-text-muted" />
                            <span className="flex-1 text-left font-medium">
                                {t('viewer.layersTitle')}
                            </span>
                            <ChevronRight
                                className={`w-4 h-4 text-nkz-text-muted transition-transform duration-200 ${
                                    isLayersSubmenuOpen ? 'rotate-90' : ''
                                }`}
                            />
                        </Button>
                        </span>

                        <LayersCascadeSubmenu
                            isOpen={isLayersSubmenuOpen}
                            side={byTouch ? 'inline' : submenuSide}
                            onMouseEnter={cancelLayersSubmenuClose}
                            onMouseLeave={scheduleLayersSubmenuClose}
                        />
                    </div>

                    {/* Addons Section (only if modules exist) */}
                    {safeModules.length > 0 && (
                        <div className="py-2 border-t border-nkz-border">
                            <div className="px-4 py-1">
                                <span className="text-xs font-semibold text-nkz-text-muted uppercase tracking-wider">
                                    {t('viewer.header.addons_section')}
                                </span>
                            </div>
                            <div className={byTouch ? 'px-1 pb-1' : 'max-h-64 overflow-y-auto px-1 pb-1'}>
                            {safeModules.map((module) => {
                                const active = isActive(module.routePath);

                                return (
                                    <Link
                                        key={module.id}
                                        to={module.routePath}
                                        onClick={() => setIsMenuOpen(false)}
                                        className={`flex items-center gap-3 px-4 py-2.5 mx-2 rounded-lg transition-all ${active
                                            ? 'bg-emerald-100 dark:bg-emerald-900/30 text-emerald-700 dark:text-emerald-400'
                                            : 'text-nkz-text-secondary hover:bg-nkz-surface-sunken'
                                            }`}
                                    >
                                        <ModuleIcon
                                            module={module}
                                            alt={moduleLabel(module, language)}
                                            variant="nav"
                                            iconClassName={`w-5 h-5 flex-shrink-0 ${active ? 'text-emerald-600 dark:text-emerald-400' : 'text-nkz-text-muted'}`}
                                        />
                                        <span className="font-medium truncate">
                                            {moduleLabel(module, language)}
                                        </span>
                                    </Link>
                                );
                            })}
                            </div>
                        </div>
                    )}

                    {/* Admin/Settings Section */}
                    {adminItems.length > 0 && (
                        <div className="py-2 border-t border-nkz-border">
                            {adminItems.map((item) => {
                                const Icon = item.icon;
                                const active = isActive(item.path);
                                return (
                                    <Link
                                        key={item.path}
                                        to={item.path}
                                        onClick={() => setIsMenuOpen(false)}
                                        className={`flex items-center gap-3 px-4 py-2.5 mx-2 rounded-lg transition-all ${active
                                            ? 'bg-nkz-info-soft text-nkz-info-strong'
                                            : 'text-nkz-text-secondary hover:bg-nkz-surface-sunken'
                                            }`}
                                    >
                                        <Icon className={`w-5 h-5 ${active ? 'text-nkz-info' : 'text-nkz-text-muted'}`} />
                                        <span className="font-medium">
                                            {t(item.label)}
                                        </span>
                                    </Link>
                                );
                            })}
                        </div>
                    )}

                    {/* Logout */}
                    <div className="py-2 border-t border-nkz-border">
                        <Button variant="ghost"
                            onClick={handleLogout}
                            className="flex items-center gap-3 px-4 py-2.5 mx-2 rounded-lg w-[calc(100%-16px)] text-left text-nkz-text-secondary hover:bg-nkz-danger-soft hover:text-nkz-danger-strong transition-all"
                        >
                            <LogOut className="w-5 h-5" />
                            <span className="font-medium">{t('layout.logout', { defaultValue: 'Cerrar sesión' })}</span>
                        </Button>
                    </div>

                    {/* Controls: Theme + Language */}
                    {!byTouch && controls}
                </div>
                )}
            </div>
        </>
    );
};

export default ViewerHeader;
