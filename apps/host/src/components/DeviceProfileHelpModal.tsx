import React from 'react';
import { X, FileJson, Download, BookOpen, AlertCircle, HelpCircle, List } from 'lucide-react';
import { Button } from '@nekazari/ui-kit';

interface DeviceProfileHelpModalProps {
    isOpen: boolean;
    onClose: () => void;
}

const SDM_ATTRIBUTES: Record<string, { attr: string; desc: string; unit: string }[]> = {
    AgriSensor: [
        { attr: 'airTemperature', desc: 'Air temperature', unit: 'CEL' },
        { attr: 'relativeHumidity', desc: 'Relative humidity', unit: '%' },
        { attr: 'atmosphericPressure', desc: 'Atmospheric pressure', unit: 'A97' },
        { attr: 'solarRadiation', desc: 'Solar radiation', unit: 'W/m2' },
        { attr: 'windSpeed', desc: 'Wind speed', unit: 'm/s' },
        { attr: 'windDirection', desc: 'Wind direction', unit: 'DD' },
        { attr: 'precipitation', desc: 'Precipitation', unit: 'mm' },
        { attr: 'soilMoisture', desc: 'Soil moisture', unit: '%' },
        { attr: 'soilTemperature', desc: 'Soil temperature', unit: 'CEL' },
        { attr: 'soilConductivity', desc: 'Soil conductivity', unit: '' },
        { attr: 'leafTemperature', desc: 'Leaf temperature', unit: 'CEL' },
        { attr: 'leafWetness', desc: 'Leaf wetness', unit: '%' },
        { attr: 'photosyntheticallyActiveRadiation', desc: 'PAR', unit: 'umol/m2s' },
        { attr: 'panelTemperature', desc: 'PV panel temperature', unit: 'CEL' },
        { attr: 'panelInclination', desc: 'Panel tilt angle', unit: 'DD' },
        { attr: 'energyProduction', desc: 'Energy production', unit: 'kWh' },
        { attr: 'batteryLevel', desc: 'Battery level', unit: '%' },
        { attr: 'rssi', desc: 'Signal strength', unit: 'dBm' },
        // Crop Health specific (CWSI engine)
        { attr: 'leafTemperature', desc: '[Crop Health] Canopy temperature for CWSI', unit: 'CEL' },
        { attr: 'trunkDiameter', desc: '[Crop Health] Trunk micro-variation for MDS', unit: 'µm' },
    ],
};

export const DeviceProfileHelpModal: React.FC<DeviceProfileHelpModalProps> = ({
    isOpen,
    onClose,
}) => {
    if (!isOpen) return null;

    const downloadTemplate = () => {
        const template = {
            name: "Agrivoltaic Station",
            description: "Weather station with temperature, humidity, solar radiation and panel tilt sensors.",
            sdm_entity_type: "AgriSensor",
            mappings: [
                {
                    incoming_key: "temp_c",
                    target_attribute: "airTemperature",
                    type: "Number",
                    transformation: "val"
                },
                {
                    incoming_key: "rel_humidity",
                    target_attribute: "relativeHumidity",
                    type: "Number",
                    transformation: "val / 100"
                },
                {
                    incoming_key: "pyranometer",
                    target_attribute: "solarRadiation",
                    type: "Number",
                    transformation: "val"
                },
                {
                    incoming_key: "wind_kph",
                    target_attribute: "windSpeed",
                    type: "Number",
                    transformation: "val * 0.27778"
                }
            ]
        };

        const blob = new Blob([JSON.stringify(template, null, 2)], { type: 'application/json' });
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = 'device-profile-template.json';
        document.body.appendChild(a);
        a.click();
        document.body.removeChild(a);
        URL.revokeObjectURL(url);
    };

    return (
        <div className="fixed inset-0 bg-black/60 flex items-center justify-center z-50 p-4">
            <div className="bg-nkz-surface rounded-2xl shadow-2xl max-w-2xl w-full max-h-[90vh] overflow-y-auto">
                {/* Header */}
                <div className="bg-gradient-to-r from-blue-600 to-indigo-700 px-6 py-5 flex justify-between items-start rounded-t-2xl">
                    <div className="flex items-center gap-3">
                        <div className="p-2 bg-white/20 rounded-lg">
                            <BookOpen className="w-6 h-6 text-white" />
                        </div>
                        <div>
                            <h2 className="text-xl font-bold text-white">Device Profile Guide</h2>
                            <p className="text-indigo-100 text-sm mt-0.5">Map your IoT data to FIWARE Smart Data Models</p>
                        </div>
                    </div>
                    <Button variant="ghost"
                        onClick={onClose}
                        className="text-white/70 hover:text-white p-1 hover:bg-white/10 rounded-lg transition"
                    >
                        <X className="w-6 h-6" />
                    </Button>
                </div>

                {/* Content */}
                <div className="p-6 space-y-6">

                    {/* Introduction */}
                    <div className="bg-nkz-info-soft border border-nkz-info/30 rounded-xl p-4">
                        <h3 className="font-semibold text-nkz-info-strong mb-2 flex items-center gap-2">
                            <HelpCircle className="w-5 h-5 text-nkz-info" />
                            What is a Device Profile?
                        </h3>
                        <p className="text-nkz-info-strong text-sm leading-relaxed">
                            A profile acts as a translator between your physical device and the platform.
                            It defines how each sensor field (e.g. <code className="bg-nkz-info-soft px-1 rounded">temp_c</code>) maps to a
                            standard SDM attribute (e.g. <code className="bg-nkz-info-soft px-1 rounded">airTemperature</code>).
                            Only mapped attributes reach the digital twin.
                        </p>
                    </div>

                    {/* Example Section */}
                    <div>
                        <h3 className="text-lg font-semibold text-nkz-text-primary mb-3">Practical Example: Weather Station</h3>
                        <div className="grid md:grid-cols-2 gap-4">
                            <div className="bg-nkz-bg-secondary rounded-xl p-4 border border-nkz-border">
                                <h4 className="text-sm font-semibold text-nkz-muted uppercase tracking-wider mb-2">Your Sensor (MQTT JSON)</h4>
                                <pre className="text-xs bg-gray-900 text-green-400 p-3 rounded-lg overflow-x-auto font-mono">
                                    {`{
  "temp_c": 24.5,
  "rel_humidity": 65,
  "pyranometer": 450
}`}
                                </pre>
                            </div>
                            <div className="flex items-center justify-center md:hidden">
                                <div className="text-nkz-muted">Translated to</div>
                            </div>
                            <div className="bg-nkz-info-soft rounded-xl p-4 border border-nkz-info/30">
                                <h4 className="text-sm font-semibold text-nkz-info-strong uppercase tracking-wider mb-2">Digital Twin (SDM)</h4>
                                <div className="space-y-2 text-sm">
                                    <div className="flex justify-between border-b border-nkz-info/30 pb-1">
                                        <span className="text-nkz-text-secondary font-mono">airTemperature</span>
                                        <span className="font-mono font-semibold text-nkz-info-strong">24.5</span>
                                    </div>
                                    <div className="flex justify-between border-b border-nkz-info/30 pb-1">
                                        <span className="text-nkz-text-secondary font-mono">relativeHumidity</span>
                                        <span className="font-mono font-semibold text-nkz-info-strong">0.65</span>
                                        <span className="text-xs text-nkz-muted self-center">( / 100 )</span>
                                    </div>
                                    <div className="flex justify-between">
                                        <span className="text-nkz-text-secondary font-mono">solarRadiation</span>
                                        <span className="font-mono font-semibold text-nkz-info-strong">450</span>
                                    </div>
                                </div>
                            </div>
                        </div>
                    </div>

                    {/* Key Concepts */}
                    <div className="grid md:grid-cols-3 gap-4">
                        <div className="p-4 border rounded-xl hover:shadow-md transition bg-nkz-surface">
                            <div className="font-semibold text-nkz-text-primary mb-1">incoming_key</div>
                            <p className="text-xs text-nkz-muted">Exact field name in the JSON your device sends over MQTT.</p>
                        </div>
                        <div className="p-4 border rounded-xl hover:shadow-md transition bg-nkz-surface">
                            <div className="font-semibold text-nkz-text-primary mb-1">target_attribute</div>
                            <p className="text-xs text-nkz-muted">Standard SDM attribute name. Must be from the list below.</p>
                        </div>
                        <div className="p-4 border rounded-xl hover:shadow-md transition bg-nkz-surface">
                            <div className="font-semibold text-nkz-text-primary mb-1">transformation</div>
                            <p className="text-xs text-nkz-muted">Optional JEXL expression (e.g. <code>val * 0.1</code>) to convert units.</p>
                        </div>
                    </div>

                    {/* Valid SDM Attributes */}
                    <div>
                        <h3 className="text-lg font-semibold text-nkz-text-primary mb-3 flex items-center gap-2">
                            <List className="w-5 h-5 text-nkz-info-strong" />
                            Valid target_attribute values (AgriSensor)
                        </h3>
                        <div className="bg-nkz-bg-secondary border border-nkz-border rounded-xl overflow-hidden">
                            <div className="max-h-48 overflow-y-auto">
                                <table className="w-full text-xs">
                                    <thead className="bg-nkz-bg-secondary sticky top-0">
                                        <tr>
                                            <th className="text-left px-3 py-2 font-semibold text-nkz-text-secondary">Attribute</th>
                                            <th className="text-left px-3 py-2 font-semibold text-nkz-text-secondary">Description</th>
                                            <th className="text-left px-3 py-2 font-semibold text-nkz-text-secondary">Unit</th>
                                        </tr>
                                    </thead>
                                    <tbody>
                                        {SDM_ATTRIBUTES.AgriSensor.map((row, i) => (
                                            <tr key={row.attr} className={i % 2 === 0 ? 'bg-nkz-surface' : 'bg-nkz-bg-secondary'}>
                                                <td className="px-3 py-1.5 font-mono text-nkz-info-strong">{row.attr}</td>
                                                <td className="px-3 py-1.5 text-nkz-text-secondary">{row.desc}</td>
                                                <td className="px-3 py-1.5 text-nkz-muted">{row.unit}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>
                        </div>
                        <p className="text-xs text-nkz-muted mt-1 italic">
                            Using a value not in this list will cause a validation error on import.
                        </p>
                    </div>

                    {/* DaTaK auto-generation */}
                    <div className="bg-nkz-success-soft border border-nkz-success/30 rounded-xl p-4">
                        <h3 className="font-semibold text-nkz-success-strong mb-2 flex items-center gap-2">
                            <FileJson className="w-5 h-5 text-nkz-success-strong" />
                            Auto-generate from DaTaK
                        </h3>
                        <p className="text-sm text-nkz-success-strong leading-relaxed">
                            If you use <a href="https://github.com/nkz-os/datak" target="_blank" rel="noopener noreferrer" className="underline font-medium">DaTaK</a> as
                            your edge gateway, it can auto-generate a compatible profile from your registered sensors:
                        </p>
                        <pre className="text-xs bg-gray-900 text-green-400 p-3 rounded-lg mt-2 font-mono overflow-x-auto">
                            {`curl http://<datak-ip>:8000/api/config/device-profile`}
                        </pre>
                        <p className="text-xs text-nkz-success-strong mt-2">
                            Save the JSON output and import it here with the "Import JSON" button.
                        </p>
                    </div>

                    {/* How to Get Data Section */}
                    <div className="bg-nkz-warning-soft border border-nkz-warning/30 rounded-xl p-4">
                        <h3 className="font-semibold text-nkz-warning-strong mb-2 flex items-center gap-2">
                            <AlertCircle className="w-5 h-5 text-nkz-warning-strong" />
                            How do I find my device's JSON format?
                        </h3>
                        <ol className="text-sm text-nkz-warning-strong space-y-2 list-decimal list-inside">
                            <li><b>Check the manual:</b> Look for "payload format", "API output" or "MQTT message".</li>
                            <li><b>Use a test tool:</b> MQTT Explorer, Postman, or the manufacturer's console.</li>
                            <li><b>Capture a message:</b> Connect your sensor to a test broker and observe the JSON.</li>
                            <li><b>Map the fields:</b> Note each field name (e.g. <code>temp_c</code>) and match it to an SDM attribute above.</li>
                        </ol>
                    </div>

                    {/* Crop Health Sensors */}
                    <div className="bg-nkz-success-soft -mx-6 px-6 py-4 border-t border-b border-nkz-success/30 mt-4">
                        <h4 className="text-sm font-semibold text-nkz-success-strong mb-2 flex items-center gap-2">
                            🌱 Crop Health Sensors
                        </h4>
                        <p className="text-xs text-nkz-success-strong mb-3">
                            For crop water stress monitoring, use these attributes. Templates available in the <code className="bg-nkz-success-soft px-1 rounded">nkz-module-crop-health/templates/</code> folder.
                        </p>
                        <div className="grid grid-cols-1 md:grid-cols-3 gap-2 text-xs">
                            <div className="bg-nkz-surface rounded-lg p-2 border border-nkz-success/30">
                                <span className="font-semibold text-nkz-success-strong">IR Canopy</span>
                                <p className="text-nkz-text-secondary">→ <code>leafTemperature</code> (CEL)</p>
                                <p className="text-nkz-muted">for CWSI calculation</p>
                            </div>
                            <div className="bg-nkz-surface rounded-lg p-2 border border-nkz-success/30">
                                <span className="font-semibold text-nkz-success-strong">Dendrometer</span>
                                <p className="text-nkz-text-secondary">→ <code>trunkDiameter</code> (µm)</p>
                                <p className="text-nkz-muted">for MDS calculation</p>
                            </div>
                            <div className="bg-nkz-surface rounded-lg p-2 border border-nkz-success/30">
                                <span className="font-semibold text-nkz-success-strong">TDR Probe</span>
                                <p className="text-nkz-text-secondary">→ <code>soilMoisture</code> (%)</p>
                                <p className="text-nkz-muted">for Water Balance</p>
                            </div>
                        </div>
                    </div>

                    {/* Action Footer */}
                    <div className="bg-nkz-bg-secondary -mx-6 -mb-6 px-6 py-4 flex flex-col md:flex-row items-center justify-between gap-4 border-t mt-2 rounded-b-2xl">
                        <div className="flex items-center gap-2 text-sm text-nkz-text-secondary">
                            <AlertCircle className="w-4 h-4 text-nkz-warning-strong" />
                            <span>Need a template to get started?</span>
                        </div>
                        <Button
                            onClick={downloadTemplate}
                            className="flex items-center gap-2 bg-indigo-600 text-white px-5 py-2.5 rounded-xl hover:bg-indigo-700 transition font-medium shadow-sm w-full md:w-auto justify-center"
                        >
                            <FileJson className="w-4 h-4" />
                            Download JSON Template
                            <Download className="w-4 h-4 ml-1 opacity-70" />
                        </Button>
                    </div>
                </div>
            </div>
        </div>
    );
};
