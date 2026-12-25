# SDM extensions registry

Every term of the platform vocabulary (`nkz:`) that deviates from Smart Data Models, and why.

A vocabulary consolidation merged the separate proposals namespace into the general one, which
erased the only machine-readable marker distinguishing a deliberate proposal from a careless
one-off. This file restores that distinction; `test_sdm_extensions_registry.py` keeps it honest.

Three states, and only these:

- **`propuesta-sdm`** — no SDM equivalent exists. Defined here with a number and tracked in the
  knowledge graph (`sdmProposal` / `sdmStatus`) with the intent of contributing it upstream.
- **`extension-declarada`** — a deviation we accept, with the reason stated. The rationale is
  copied from the term's note in `config/ngsi-ld-context.notes.json`; it is never invented.
- **`sin-revisar`** — **explicit debt, not an accepted deviation.** Nobody has justified this term
  yet. Each one should end up either promoted to one of the two states above, or removed from the
  context if nothing uses it any more. Rationale reads `Not yet reviewed` precisely so that it
  cannot be mistaken for a justification.

An undeclared extension is forbidden: indistinguishable from an oversight, and the registry test
fails on it.

| Term | Kind | Status | Rationale |
|---|---|---|---|
| `activeAlgorithm` | atributo | extension-declarada | GreenEnergyGenerator: orientation rule chosen for a solar park (JSON Logic or a preset id); not modelled in SDM |
| `activeLime` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `actualPlantingDate` | atributo | extension-declarada | Crop-cycle start recorded by a completed field operation; SDM AgriCrop has no instance-level actual date |
| `actualTerminationDate` | atributo | extension-declarada | Crop-cycle end recorded by a completed harvest or termination operation; no SDM equivalent |
| `AgriCropDeclaration` | entidad | extension-declarada | Annual per-parcel crop declaration for agricultural subsidy and crop-register reporting; SDM AgriCrop models the crop, not a per-campaign declaration |
| `AgriCropObservation` | entidad | extension-declarada | Platform extension of SDM AgriCrop (which lacks observation/image capture semantics) |
| `AgriCropSeason` | entidad | sin-revisar | Not yet reviewed |
| `AgriDevice` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `AgriEnergyTracker` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `AgriEquipment` | entidad | extension-declarada | Platform extension — no SDM type exists for generic agricultural equipment |
| `AgriOperation` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `AgriParcelZone` | entidad | extension-declarada | Homogeneous terrain or management subunit within a parcel; SDM AgriParcel models the whole parcel, not subunits |
| `AgriPlant` | entidad | propuesta-sdm | SDM-006 (smart-data-models/incubated#283) |
| `AgriPlantSample` | entidad | propuesta-sdm | SDM-007 (smart-data-models/incubated#283) |
| `AgriRobot` | entidad | extension-declarada | Alias for AgriculturalRobot — both resolve to nkz:AgriculturalRobot |
| `AgriSensor` | entidad | extension-declarada | Platform extension — SAREF4AGRI has no AgriSensor class (only specific sensor types like Pluviometer, Thermome |
| `AgriSoilExtended` | entidad | propuesta-sdm | SDM-001 |
| `AgriculturalImplement` | entidad | extension-declarada | Platform extension — no SDM type exists for agricultural implements |
| `AgriculturalMachine` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `AgriculturalRobot` | entidad | extension-declarada | Platform extension — no equivalent in SAREF4AGRI or any SDM catalog |
| `AgriculturalTractor` | entidad | extension-declarada | Platform extension — no SDM type exists for agricultural tractors |
| `AgriSoilSample` | entidad | propuesta-sdm | SDM-008 (smart-data-models/incubated#283) |
| `airTemperatureMax` | atributo | extension-declarada | Window statistic of airTemperature (DaTaK) |
| `airTemperatureMin` | atributo | extension-declarada | Window statistic of airTemperature (DaTaK) |
| `airTemperatureStdDev` | atributo | extension-declarada | Window statistic of airTemperature (DaTaK) |
| `ammoniumN` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `analysisMethod` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `BaselineScenario` | entidad | extension-declarada | Baseline scenario for carbon accounting; no SDM equivalent, SDM SimulationScenario is a hydraulic scenario, not a carbon baseline |
| `axisAzimuth` | atributo | extension-declarada | SolarTracker: azimuth of the rotation axis, degrees clockwise from north; gives the sign of the tracker angle; not modelled in SDM |
| `boron` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `bulkDensity` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `calcium` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `canopyDiameter` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `CarbonAssessment` | entidad | extension-declarada | Annual carbon balance of a parcel; no SDM equivalent |
| `carbonates` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `CarbonCalculationRun` | entidad | extension-declarada | Record of one carbon engine run with a snapshot of its inputs; no SDM equivalent |
| `CarbonStock` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `cationExchangeCapacity` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `cec` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `channelOverrides` | atributo | extension-declarada | Per-channel feature or context that differs from the device default; SDM Device has no per-channel model |
| `chloride` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `clay` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `clearanceHeight` | atributo | extension-declarada | SolarTracker: height of the rotation axis above the ground, in m; SDM `altitude` is above sea level |
| `coarseFragments` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `CompostRecipe` | entidad | sin-revisar | Not yet reviewed |
| `copper` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `CropAdvisory` | entidad | extension-declarada | Agronomic management advice issued by a rule engine per rule and phenological stage; SDM AgriCrop and Alert do not model management advice |
| `CropHealthAssessment` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `CropHealthZoneAssessment` | entidad | extension-declarada | Zone-level variant of CropHealthAssessment; no SDM equivalent |
| `cropLifecycle` | atributo | extension-declarada | Annual or perennial, decides the degree-day accumulation window; not modelled in SDM |
| `cropManagement` | atributo | extension-declarada | Organic or conventional production of one crop cycle, on its sowing operation; not modelled in SDM |
| `cropRole` | atributo | extension-declarada | Role of a crop cycle in a rotation (main, cover, catch crop); not modelled in SDM |
| `cropSeason` | atributo | extension-declarada | Crop-plan season label grouping planned cycles; not modelled in SDM |
| `cropSegmentSeq` | atributo | extension-declarada | Order of a planned cycle within its crop-plan season; not modelled in SDM |
| `crownDiameter` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `DataProcessingJob` | entidad | extension-declarada | Record of a data processing job run on platform data; no SDM equivalent |
| `dateAnalysed` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `datePlanted` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `dateSampled` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `dateZoned` | atributo | propuesta-sdm | Attribute of AgriManagementZone (smart-data-models/incubated#283) |
| `deploymentId` | atributo | extension-declarada | Id of the device's current deployment, linking it to its versioned installation history; not modelled in SDM |
| `DeviceCommand` | entidad | extension-declarada | Platform extension — MQTT device command tracking |
| `DeviceProfile` | entidad | extension-declarada | IoT ingestion mapping profile applied to devices; SDM DeviceModel describes manufacturer and hardware model, not ingestion mapping |
| `DigitalAsset` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `DiseaseRiskAssessment` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `electricalConductivity` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `ElevationSource` | entidad | extension-declarada | Registry entry for a custom elevation (DEM) data source; no SDM equivalent |
| `EnergyMeter` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `EnergyStorageSystem` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `expectedTerminationDate` | atributo | extension-declarada | Planned end of a crop cycle in a crop plan; SDM has harvesting intervals only for crop types |
| `hasAgriManagementZone` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `hasSowingOperation` | atributo | extension-declarada | Relationship from a field operation to the sowing operation that opened its crop cycle; not modelled in SDM |
| `declaredCampaigns` | atributo | extension-declarada | Past campaigns of a parcel declared without dates (crop, variety, yield, fallow); SDM has no undated crop history |
| `actualETmm` | atributo | extension-declarada | CropHealthAssessment: actual crop evapotranspiration of the day, in mm; not modelled in SDM |
| `asiPct` | atributo | extension-declarada | CropHealthAssessment: Agricultural Stress Index, in percent |
| `baselineYieldKgHa` | atributo | extension-declarada | CropHealthAssessment: reference yield, in kg/ha |
| `compactionAdvisory` | atributo | extension-declarada | CropHealthAssessment: code of the compaction advice; not modelled in SDM |
| `compactionMoistureWarning` | atributo | extension-declarada | CropHealthAssessment: whether the soil moisture raises the compaction risk; not modelled in SDM |
| `compactionRequiresVerification` | atributo | extension-declarada | CropHealthAssessment: whether the compaction risk needs a check in the field; not modelled in SDM |
| `compactionRiskFactors` | atributo | extension-declarada | CropHealthAssessment: factors that contribute to the compaction risk; not modelled in SDM |
| `compactionRiskLevel` | atributo | extension-declarada | CropHealthAssessment: soil compaction risk class; not modelled in SDM |
| `compactionRiskScore` | atributo | extension-declarada | CropHealthAssessment: soil compaction risk score, 0 to 100; not modelled in SDM |
| `compactionSusceptibilityScore` | atributo | extension-declarada | CropHealthAssessment: susceptibility of the soil to compaction, 0 to 100; not modelled in SDM |
| `compactionVigorConcern` | atributo | extension-declarada | CropHealthAssessment: whether low vigour suggests compaction; not modelled in SDM |
| `compositeStageKy` | atributo | extension-declarada | CropHealthAssessment: yield response factor of the stage used in the composite stress index (FAO-33 Ky); not modelled in SDM |
| `compositeStressIndex` | atributo | extension-declarada | CropHealthAssessment: weighted stress index combining water, thermal and vigour stress, 0 to 100; not modelled in SDM |
| `compositeThermalContribution` | atributo | extension-declarada | CropHealthAssessment: contribution of thermal stress to the composite stress index; not modelled in SDM |
| `compositeVigorContribution` | atributo | extension-declarada | CropHealthAssessment: contribution of vigour to the composite stress index; not modelled in SDM |
| `compositeWaterContribution` | atributo | extension-declarada | CropHealthAssessment: contribution of water stress to the composite stress index; not modelled in SDM |
| `cwsiBaselineId` | atributo | extension-declarada | CropHealthAssessment: identifier of the published baseline of the Crop Water Stress Index |
| `cwsiDataFidelity` | atributo | extension-declarada | CropHealthAssessment: fidelity class of the inputs of the Crop Water Stress Index |
| `cwsiLstDate` | atributo | extension-declarada | CropHealthAssessment: acquisition date of the land surface temperature behind the Crop Water Stress Index |
| `cwsiTempSource` | atributo | extension-declarada | CropHealthAssessment: source of the canopy temperature of the Crop Water Stress Index |
| `cwsiValue` | atributo | extension-declarada | CropHealthAssessment: Crop Water Stress Index, 0 to 1 |
| `deepPercolationMm` | atributo | extension-declarada | CropHealthAssessment: water lost below the root zone in the day, in mm; not modelled in SDM |
| `depletionFractionP` | atributo | extension-declarada | CropHealthAssessment: fraction of the available soil water the crop can deplete before stress (FAO-56 p), 0 to 1; not modelled in SDM |
| `dominantStressor` | atributo | extension-declarada | CropHealthAssessment: main source of stress (water, thermal, vigor or none); not modelled in SDM |
| `growthAnomaly` | atributo | extension-declarada | CropHealthAssessment: departure of growth from the expected value; not modelled in SDM |
| `irrigationMm` | atributo | extension-declarada | CropHealthAssessment: irrigation need derived from the soil water balance, in mm |
| `kc` | atributo | extension-declarada | CropHealthAssessment: crop coefficient at the current stage (FAO-56); not modelled in SDM |
| `mdsRatio` | atributo | extension-declarada | CropHealthAssessment: maximum daily shrinkage over its reference value |
| `mdsSeverity` | atributo | extension-declarada | CropHealthAssessment: severity class of the maximum daily shrinkage |
| `mdsValue` | atributo | extension-declarada | CropHealthAssessment: maximum daily shrinkage of the trunk, in micrometres |
| `meteoFidelity` | atributo | extension-declarada | CropHealthAssessment: fidelity class of each weather variable used in the assessment; not modelled in SDM |
| `overallSeverity` | atributo | extension-declarada | CropHealthAssessment: overall severity class of the assessment; not modelled in SDM |
| `phenologyDeviation` | atributo | extension-declarada | CropHealthAssessment: departure of the phenology from the expected calendar; not modelled in SDM |
| `phenologySource` | atributo | extension-declarada | CropHealthAssessment: source of the phenology parameters; not modelled in SDM |
| `phenologyStage` | atributo | extension-declarada | CropHealthAssessment, CropAdvisory: current phenological stage of the crop; not modelled in SDM |
| `predictedYieldKgHa` | atributo | extension-declarada | CropHealthAssessment: predicted yield, in kg/ha |
| `recommendedAction` | atributo | extension-declarada | CropHealthAssessment: action recommended by the assessment; not modelled in SDM |
| `sarDataFidelity` | atributo | extension-declarada | CropHealthAssessment: fidelity class of the radar inputs; not modelled in SDM |
| `sarFloodStage` | atributo | extension-declarada | CropHealthAssessment: flood stage class seen by radar imagery; not modelled in SDM |
| `sarIsFlooded` | atributo | extension-declarada | CropHealthAssessment: whether radar imagery shows the parcel flooded; not modelled in SDM |
| `sarSurfaceMoisture` | atributo | extension-declarada | CropHealthAssessment: surface moisture index from radar backscatter, 0 to 1; not modelled in SDM |
| `sarWaterloggingRisk` | atributo | extension-declarada | CropHealthAssessment: waterlogging risk class from radar imagery; not modelled in SDM |
| `seasonStart` | atributo | extension-declarada | CropHealthAssessment: date the degree-day accumulation of the crop cycle starts; not modelled in SDM |
| `shadeFraction` | atributo | extension-declarada | CropHealthAssessment: daily fraction of photosynthetically active radiation intercepted by the panels, 0 to 1 |
| `shadeObservedAt` | atributo | extension-declarada | CropHealthAssessment: time of the last radiation sample behind the shade fraction |
| `signalMapping` | atributo | extension-declarada | GreenEnergyGenerator: which measurement feeds each input of the park's algorithm; not modelled in SDM |
| `soilAWCmm` | atributo | extension-declarada | CropHealthAssessment: available water capacity of the root zone, in mm; not modelled in SDM |
| `soilClayPct` | atributo | extension-declarada | CropHealthAssessment, CarbonAssessment: clay content of the soil, in percent; not modelled in SDM |
| `soilDataSource` | atributo | extension-declarada | CropHealthAssessment: identifier of the dataset the soil properties come from; not modelled in SDM |
| `soilFieldCapacity` | atributo | extension-declarada | CropHealthAssessment: volumetric water content at field capacity, in cm3/cm3; not modelled in SDM |
| `soilKsatMmH` | atributo | extension-declarada | CropHealthAssessment: saturated hydraulic conductivity of the soil, in mm/h; not modelled in SDM |
| `soilSandPct` | atributo | extension-declarada | CropHealthAssessment: sand content of the soil, in percent; not modelled in SDM |
| `soilScsGroup` | atributo | extension-declarada | CropHealthAssessment: SCS hydrologic soil group (A to D); not modelled in SDM |
| `soilStressLevel` | atributo | extension-declarada | CropHealthAssessment: water stress class given by the soil water balance; not modelled in SDM |
| `soilSuitabilityConfidence` | atributo | extension-declarada | CropHealthAssessment: confidence class of the soil suitability verdict; not modelled in SDM |
| `soilSuitabilityDetail` | atributo | extension-declarada | CropHealthAssessment: soil suitability result per factor (pH, texture, drainage); not modelled in SDM |
| `soilSuitabilityReason` | atributo | extension-declarada | CropHealthAssessment: main reason for the soil suitability verdict; not modelled in SDM |
| `soilSuitabilitySource` | atributo | extension-declarada | CropHealthAssessment: source of the crop soil requirements behind the verdict; not modelled in SDM |
| `soilSuitabilityVerdict` | atributo | extension-declarada | CropHealthAssessment: verdict on the suitability of the soil for the crop; not modelled in SDM |
| `soilWaterConfidence` | atributo | extension-declarada | CropHealthAssessment: confidence class of the soil water estimate; not modelled in SDM |
| `soilWaterMm` | atributo | extension-declarada | CropHealthAssessment: water stored in the root zone, in mm; not modelled in SDM |
| `soilWaterRatio` | atributo | extension-declarada | CropHealthAssessment: water stored in the root zone over its available water capacity, 0 to 1; not modelled in SDM |
| `soilWiltingPoint` | atributo | extension-declarada | CropHealthAssessment: volumetric water content at wilting point, in cm3/cm3; not modelled in SDM |
| `stageProgressPct` | atributo | extension-declarada | CropHealthAssessment: progress within the current stage, in percent; not modelled in SDM |
| `stressCoefficientKs` | atributo | extension-declarada | CropHealthAssessment: water stress coefficient (FAO-56 Ks), 0 to 1; not modelled in SDM |
| `tci` | atributo | extension-declarada | CropHealthAssessment: Temperature Condition Index, 0 to 100; not modelled in SDM |
| `tciSource` | atributo | extension-declarada | CropHealthAssessment: source of the temperature behind the Temperature Condition Index; not modelled in SDM |
| `thermalCondition` | atributo | extension-declarada | CropHealthAssessment: thermal condition of the crop (no_stress, heat or frost classes); not modelled in SDM |
| `thermalDataFidelity` | atributo | extension-declarada | CropHealthAssessment: fidelity class of the thermal inputs; not modelled in SDM |
| `thermalSeverity` | atributo | extension-declarada | CropHealthAssessment: severity class of the thermal condition; not modelled in SDM |
| `underPanelWaterStressFidelity` | atributo | extension-declarada | CropHealthAssessment: fidelity class of the inputs of the under-panel water stress index |
| `underPanelWaterStressIndex` | atributo | extension-declarada | CropHealthAssessment: water stress index under solar panels, 0 (no stress) to 1 (full stress) |
| `underPanelWaterStressObservedAt` | atributo | extension-declarada | CropHealthAssessment: time of the observation behind the under-panel water stress index |
| `vci` | atributo | extension-declarada | CropHealthAssessment: Vegetation Condition Index, 0 to 100; not modelled in SDM |
| `vhi` | atributo | extension-declarada | CropHealthAssessment: Vegetation Health Index, 0 to 100; not modelled in SDM |
| `vigorCondition` | atributo | extension-declarada | CropHealthAssessment: crop vigour class; not modelled in SDM |
| `vigorDataFidelity` | atributo | extension-declarada | CropHealthAssessment: fidelity class of the vigour inputs; not modelled in SDM |
| `vigorIndex` | atributo | extension-declarada | CropHealthAssessment: crop vigour index, 0 to 1; not modelled in SDM |
| `vigorIndexUsed` | atributo | extension-declarada | CropHealthAssessment: name of the vegetation index behind the vigour index; not modelled in SDM |
| `vpdKpa` | atributo | extension-declarada | CropHealthAssessment: vapour pressure deficit of the air, in kPa |
| `waterBalanceDeficit` | atributo | extension-declarada | CropHealthAssessment: precipitation minus crop evapotranspiration, in mm; not modelled in SDM |
| `waterDeficitMm` | atributo | extension-declarada | CropHealthAssessment: water deficit of the root zone, in mm; not modelled in SDM |
| `waterStressFidelity` | atributo | extension-declarada | CropHealthAssessment: fidelity class of the inputs of the water stress index; not modelled in SDM |
| `waterStressIndex` | atributo | extension-declarada | CropHealthAssessment: water stress index, 0 (no stress) to 1 (full stress); not modelled in SDM |
| `waterStressLevel` | atributo | extension-declarada | CropHealthAssessment: water stress class of the parcel (none, mild, moderate, high, no_data or not_needed); not modelled in SDM |
| `waterStressMethod` | atributo | extension-declarada | CropHealthAssessment: method behind the water stress class (cwsi_sensor, balance or none); not modelled in SDM |
| `waterStressObservedAt` | atributo | extension-declarada | CropHealthAssessment: time of the observation behind the water stress index; not modelled in SDM |
| `waterStressPhaseBasis` | atributo | extension-declarada | CropHealthAssessment: data used to decide the stage behind the water stress class (gdd or gdd_ndvi) |
| `waterStressPhaseNote` | atributo | extension-declarada | CropHealthAssessment: note on the water stress class at this stage (rdi: regulated deficit irrigation) |
| `waterStressReferenceSources` | atributo | extension-declarada | CropHealthAssessment: identifiers of the published references behind the water stress class; not modelled in SDM |
| `waterloggingDrainageRateMmH` | atributo | extension-declarada | CropHealthAssessment: drainage rate of the soil, in mm/h; not modelled in SDM |
| `waterloggingExcessMm` | atributo | extension-declarada | CropHealthAssessment: water in excess of the storage of the root zone, in mm; not modelled in SDM |
| `waterloggingRiskLevel` | atributo | extension-declarada | CropHealthAssessment: waterlogging risk class; not modelled in SDM |
| `waterloggingSaturationHours` | atributo | extension-declarada | CropHealthAssessment: estimated hours of saturation, in hours; not modelled in SDM |
| `wueBiomassKg` | atributo | extension-declarada | CropHealthAssessment: estimated biomass used in the water use efficiency, in kg/ha; not modelled in SDM |
| `wueKgM3` | atributo | extension-declarada | CropHealthAssessment: water use efficiency, in kg of biomass per m3 of water |
| `wueStatus` | atributo | extension-declarada | CropHealthAssessment: status of the water use efficiency estimate (operational, advisory or suppressed); not modelled in SDM |
| `wueTrend` | atributo | extension-declarada | CropHealthAssessment: trend of the water use efficiency (improving, stable or declining); not modelled in SDM |
| `wueWaterAppliedMm` | atributo | extension-declarada | CropHealthAssessment: irrigation water applied used in the water use efficiency, in mm; not modelled in SDM |
| `yieldGapConfidence` | atributo | extension-declarada | CropHealthAssessment: confidence class of the yield estimate |
| `yieldUtilizationPct` | atributo | extension-declarada | CropHealthAssessment: share of the maximum yield reached, in percent |
| `hasAgriPlant` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `hasAgriPlantReplacement` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `height` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `iron` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `irrigationRegime` | atributo | extension-declarada | Rainfed or irrigated regime of one crop cycle; SDM has only the parcel's irrigation equipment type and the crop's watering frequency |
| `laboratory` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `LivestockAnimal` | entidad | extension-declarada | Platform extension — SAREF4AGRI has no LivestockAnimal class |
| `LivestockFarm` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `LivestockGroup` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `LivestockProduction` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `magnesium` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `manganese` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `mobility` | atributo | extension-declarada | Whether a device stays in place (fixed) or moves (mobile); SDM Device has no such property |
| `nitrateN` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `nitrogen` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `numberOfSubsamples` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `observationContext` | atributo | extension-declarada | Medium a device measures (air, soil, plant, water) and where in it; SDM Device has no such property |
| `observesFeature` | atributo | extension-declarada | SDM Device has no feature-of-interest relation; maps to W3C SOSA sosa:hasFeatureOfInterest |
| `OpenChannelFlow` | entidad | sin-revisar | Not yet reviewed |
| `organicCarbon` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `organicMatter` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `otherResults` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `penetrationResistance` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `phenologicalStage` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `phosphorus` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `phosphorusAvailable` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `phosphorusMethod` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `PhotovoltaicInstallation` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `plantCode` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `plantingDateSource` | atributo | extension-declarada | Provenance of plantingDate (planned or manually declared); not modelled in SDM |
| `plantStatus` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `plantTissue` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `positionInRow` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `potassium` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `potassiumExchangeable` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `potassiumMethod` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `precipitationMax` | atributo | extension-declarada | Window statistic of precipitation (DaTaK) |
| `precipitationMin` | atributo | extension-declarada | Window statistic of precipitation (DaTaK) |
| `precipitationStdDev` | atributo | extension-declarada | Window statistic of precipitation (DaTaK) |

| `ProjectScenario` | entidad | extension-declarada | Project scenario with carbon-related practices; no SDM equivalent, SDM SimulationScenario is hydraulic |
| `relativeHumidityMax` | atributo | extension-declarada | Window statistic of relativeHumidity (DaTaK) |
| `relativeHumidityMin` | atributo | extension-declarada | Window statistic of relativeHumidity (DaTaK) |
| `relativeHumidityStdDev` | atributo | extension-declarada | Window statistic of relativeHumidity (DaTaK) |
| `rowNumber` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `sampleCode` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `sand` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `SatelliteImageObservation` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `SigpacEnclosure` | entidad | extension-declarada | Spanish SIGPAC land enclosure used for agricultural subsidy reporting; country-specific cadastral concept with no SDM equivalent |
| `sigpacEnclosures` | atributo | extension-declarada | SIGPAC enclosures a parcel overlaps, looked up from its geometry (national SIGPAC service); SDM AgriParcel has no LPIS reference list |
| `sigpacRetrievedAt` | atributo | extension-declarada | When the SIGPAC enclosures of a parcel were last looked up (DateTime), also when none overlap; SDM AgriParcel has no date of an LPIS lookup |
| `silt` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `sodium` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `SoilDerivedRaster` | entidad | propuesta-sdm | SDM-004 |
| `soilMoistureMax` | atributo | extension-declarada | Window statistic of soilMoisture (DaTaK) |
| `soilMoistureMin` | atributo | extension-declarada | Window statistic of soilMoisture (DaTaK) |
| `soilMoistureStdDev` | atributo | extension-declarada | Window statistic of soilMoisture (DaTaK) |
| `SoilSamplingPoint` | entidad | propuesta-sdm | SDM-002 |
| `SoilSurvey` | entidad | propuesta-sdm | SDM-003 |
| `soilTemperatureMax` | atributo | extension-declarada | Window statistic of soilTemperature (DaTaK) |
| `soilTemperatureMin` | atributo | extension-declarada | Window statistic of soilTemperature (DaTaK) |
| `soilTemperatureStdDev` | atributo | extension-declarada | Window statistic of soilTemperature (DaTaK) |
| `solarRadiationMax` | atributo | extension-declarada | Window statistic of solarRadiation (DaTaK) |
| `solarRadiationMin` | atributo | extension-declarada | Window statistic of solarRadiation (DaTaK) |
| `solarRadiationStdDev` | atributo | extension-declarada | Window statistic of solarRadiation (DaTaK) |
| `sowingWindowEnd` | atributo | extension-declarada | End of the planned sowing window of a crop cycle; not modelled in SDM |
| `sowingWindowStart` | atributo | extension-declarada | Start of the planned sowing window of a crop cycle; not modelled in SDM |
| `sulphur` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `terminationDate` | atributo | extension-declarada | Declared end of a crop cycle when a plan segment is closed; not modelled in SDM |
| `terminationMethod` | atributo | extension-declarada | How a crop cycle ends (harvest, roller crimper, mowing, incorporation, grazing); not modelled in SDM |
| `timeSource` | atributo | extension-declarada | Provenance of the main timestamp of the entity: device (reported by the device), server (receipt time fallback) or user (given by a person). On DeviceMeasurement it qualifies dateObserved; on AgriParcelOperation it qualifies startedAt and only user is used, absent meaning the start time is not known |
| `totalNitrogen` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `trunkPerimeter` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `trunkPerimeterHeight` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `VegetationIndex` | entidad | propuesta-sdm | SDM-005 |
| `WaterStorage` | entidad | sin-revisar | Not yet reviewed |
| `affectedVariables` | atributo | extension-declarada | Platform extension — variables the Alert affects; SDM Alert has no such field |
| `alertType` | atributo | extension-declarada | Platform extension — alert sub-type (frost, water_stress, …) not modelled in SDM Alert |
| `area` | atributo | sin-revisar | Not yet reviewed |
| `awc` | atributo | extension-declarada | Available water capacity of soil on AgriSoil and SoilDerivedRaster; no SDM equivalent |
| `belongsTo` | atributo | sin-revisar | Not yet reviewed |
| `calibrationConfig` | atributo | extension-declarada | Structured per-channel calibration configuration of a sensor on Device, AgriSensor and AgriDevice; SDM Device has dateLastCalibration and a generic configuration, not per-channel calibration |
| `campaignYear` | atributo | extension-declarada | Subsidy campaign year of an AgriCropDeclaration; no SDM equivalent |
| `category` | atributo | extension-declarada | SDM ManufacturingMachine does not declare this property; used to discriminate tractor / implement / robot / harvester. Harvester (self-propelled combine) added because the official catalogue offers no canonical type for harvesting machinery, and operation-level telemetry (yield, fuelConsumption, areaWorked, grainLosses, workQuality) appears in no published SDM schema. Already consumed by gis-routing. |
| `cifEntidadHabilitada` | atributo | extension-declarada | Spanish tax identifier of the authorised entity on AgriFarm, for regulatory reporting; SDM legalId on Animal is for livestock, not farms |
| `commandType` | atributo | extension-declarada | Type of a command sent to a device, on DeviceCommand; no SDM equivalent |
| `confidence` | atributo | extension-declarada | Platform extension — model confidence on the emitted Alert |
| `cropType` | atributo | extension-declarada | Text label of the crop on AgriParcel and AgriParcelOperation; SDM models the crop in AgriCrop via hasAgriCrop and agroVocConcept, with no cropType attribute |
| `currentMoisture` | atributo | sin-revisar | Not yet reviewed |
| `currentTask` | atributo | sin-revisar | Not yet reviewed |
| `dataFidelity` | atributo | extension-declarada | Platform extension — provenance tier (iot / parcel_weather / regional_proxy) of the data feeding the assessment |
| `dataSource` | atributo | extension-declarada | Logical origin of a record (for example manual, sensor, laboratory analysis) on soil, operation and compost entities; SDM source is a URL of the original data, not a logical origin |
| `dataSources` | atributo | extension-declarada | Provenance list; SDM has no multi-source provenance attribute (singular `dataSource` predates it) |
| `declaredArea` | atributo | extension-declarada | Declared area in hectares on AgriCropDeclaration; SDM AgriParcel area is the physical parcel surface in square metres, not a declared area |
| `declaredCrop` | atributo | extension-declarada | Crop declared in an AgriCropDeclaration; no SDM equivalent |
| `deficitMm` | atributo | sin-revisar | Not yet reviewed |
| `deltaT` | atributo | extension-declarada | Psychrometric wet-bulb depression (degrees Celsius) on WeatherObserved, used for spray-window assessment; absent from SDM Weather. Candidate for an SDM proposal |
| `derivedFrom` | atributo | extension-declarada | Relationship from an AgriParcelOperation to the operation it derives from; SDM AgriParcelOperation has workOrder and workRecord to external URLs, not a link between operations |
| `eligibleArea` | atributo | extension-declarada | Eligible area in hectares of a SigpacEnclosure for subsidy purposes; SDM AgriParcel area is the total physical area, not an eligible surface |
| `engineHours` | atributo | extension-declarada | Engine operating hours from machinery telemetry on AgriParcelOperation, AgriculturalRobot, AgriculturalTractor, Device and ManufacturingMachine; SDM ManufacturingMachine has no engineHours. Candidate for an SDM proposal |
| `engineSpeed` | atributo | extension-declarada | Instantaneous engine speed telemetry on AgriculturalTractor, Device and ManufacturingMachine; SDM rotationalSpeed is the nominal maximum speed from the datasheet, not live telemetry |
| `et0` | atributo | extension-declarada | FAO-56 reference evapotranspiration; absent from SDM dataModel.Weather |
| `evaluationData` | atributo | extension-declarada | Structured evaluation metadata of a risk assessment on Alert (factors, spell, disease, recommended action); SDM Alert.data is the raw retrieved payload |
| `executedAt` | atributo | extension-declarada | Execution timestamp of a DeviceCommand; SDM startedAt and endedAt of AgriParcelOperation concern field operations, not device commands |
| `fertilizerComposition` | atributo | extension-declarada | Free-text N-P-K grade of the applied fertilizer as written in the field notebook; no SDM equivalent on AgriParcelOperation |
| `fertilizerRate` | atributo | extension-declarada | Applied product rate per hectare on a fertilization operation; SDM AgriParcelOperation only has a total quantity |
| `fertilizerType` | atributo | extension-declarada | Product or type name on a fertilization operation; SDM links a product entity instead (hasAgriProductType) |
| `fieldCapacity` | atributo | extension-declarada | Soil field capacity on AgriSoilExtended and AgriSoil, consumed by agronomic models; absent from SDM AgriSoil. Candidate for an SDM proposal |
| `forecast7d` | atributo | sin-revisar | Not yet reviewed |
| `fuelLevel` | atributo | extension-declarada | Fuel level of machinery on AgriculturalRobot, AgriculturalTractor, Device and ManufacturingMachine; SDM Device batteryLevel and Tank level do not represent fuel |
| `gddAccumulated` | atributo | extension-declarada | Accumulated growing degree days (unit code DD) on WeatherObserved and CropHealthAssessment; absent from SDM WeatherObserved and AgriParcelRecord. Candidate for an SDM proposal |
| `harvestDate` | atributo | extension-declarada | Harvest date of a crop cycle on AgriCrop; SDM harvestingInterval holds recommended recurring intervals for the species, not the date of a concrete cycle |
| `harvestedWeight` | atributo | extension-declarada | Fresh weight harvested by a harvesting operation; SDM AgriParcelOperation only has a generic total quantity |
| `hasAgriCropDeclaration` | atributo | extension-declarada | Relationship from a SigpacEnclosure to its AgriCropDeclaration; no SDM equivalent |
| `hasAgriFarm` | atributo | extension-declarada | Relationship from an AgriParcel to its AgriFarm; SDM AgriFarm has hasAgriParcel in the opposite direction and AgriParcel has no such link |
| `hasArticleSource` | atributo | sin-revisar | Not yet reviewed |
| `hasDeviceProfile` | atributo | extension-declarada | Relationship from a Device or AgriSensor to its DeviceProfile; SDM Device has refDeviceModel for the hardware model, not an ingestion mapping profile |
| `hasSoilSample` | atributo | sin-revisar | Not yet reviewed |
| `hasSoilSurvey` | atributo | sin-revisar | Not yet reviewed |
| `hasTrialSite` | atributo | sin-revisar | Not yet reviewed |
| `hasVegetationIndex` | atributo | sin-revisar | Not yet reviewed |
| `healthConfig` | atributo | extension-declarada | Health thresholds and timeouts for sensor monitoring on Device, AgriSensor and AgriDevice; SDM Device.configuration is technical device configuration, not monitoring thresholds |
| `horizons` | atributo | extension-declarada | Soil profile by depth layers on AgriSoilExtended, SoilSamplingPoint and AgriSoilSample; SDM AgriSoil is flat with no depth profile. Candidate for an SDM proposal |
| `hydrologicGroup` | atributo | extension-declarada | Soil hydrologic group (SCS classes A to D) on AgriSoilExtended; no SDM equivalent. Candidate for an SDM proposal |
| `icon` | atributo | extension-declarada | Map icon of an asset on AgriculturalRobot, Device and AgriParcel; SDM DeviceModel has image, not a map icon |
| `inputMethod` | atributo | extension-declarada | How an AgriCrop record was created (for example pending or declared); no SDM equivalent |
| `instrumentation` | atributo | extension-declarada | Instrumentation used in a SoilSurvey campaign; no SDM equivalent. Candidate for an SDM proposal |
| `isSilenced` | atributo | extension-declarada | Flag that silences monitoring alerts on Device, AgriSensor and AgriDevice; SDM Device.deviceState is the operational state, not alert silencing |
| `laboratoryReference` | atributo | extension-declarada | Laboratory reference of a soil analysis on SoilSamplingPoint and AgriSoilSample; no SDM equivalent. Candidate for an SDM proposal |
| `lastComputed` | atributo | sin-revisar | Not yet reviewed |
| `lastHeartbeat` | atributo | sin-revisar | Not yet reviewed |
| `locatedAt` | atributo | sin-revisar | Not yet reviewed |
| `modelRotation` | atributo | extension-declarada | 3D viewer rotation (heading, pitch, roll in degrees) of an asset or machine on AgriParcel, AutonomousMobileRobot, ManufacturingMachine, AgriBuilding, AgriGreenhouse and AgriEnergyTracker; no SDM equivalent |
| `modelScale` | atributo | extension-declarada | 3D viewer scale factor of an asset or robot model on AgriParcel, AutonomousMobileRobot, ManufacturingMachine, AgriBuilding and AgriGreenhouse; no SDM equivalent |
| `moisture` | atributo | extension-declarada | Generic moisture reading, including grain moisture, on DeviceMeasurement, Device and AgriculturalImplement; SDM soilMoistureVwc is volumetric soil moisture, not grain or generic moisture |
| `mqttTopic` | atributo | extension-declarada | Target MQTT topic of a DeviceCommand; no SDM equivalent |
| `municipalityCode` | atributo | extension-declarada | INE municipality code; SDM `address.addressLocality` carries a name, not a code |
| `nitrogenContent` | atributo | extension-declarada | N content of the applied product, % of product; SDM AgriParcelOperation has none and AgriFertilize nests it in an opaque subtype array |
| `nitrogenForm` | atributo | extension-declarada | Form of the applied N (ureic, ammoniacal, nitric, organic, mixed), which fertilization rules depend on; not modelled in SDM |
| `observes` | atributo | extension-declarada | Relationship from a Device or AgriSensor to the station or feature it observes; no SDM equivalent |
| `operationType` | atributo | sin-revisar | Not yet reviewed |
| `organicFertilizer` | atributo | extension-declarada | Whether the applied fertilizer is organic; not modelled in SDM AgriParcelOperation |
| `parcelVersionId` | atributo | extension-declarada | Identifier of the parcel geometry or state version linked to an AgriSoilExtended profile; no SDM equivalent |
| `payload` | atributo | extension-declarada | JSON payload of a DeviceCommand, and payload capacity on AgriculturalRobot; no SDM equivalent |
| `phosphorusPentoxideContent` | atributo | extension-declarada | P2O5 content of the applied product, % of product; same gap as nitrogenContent |
| `ph` | atributo | extension-declarada | Soil or sensor pH on DeviceMeasurement, AgriSensor, AgriSoilExtended and CropHealthAssessment; SDM has soilPh in AgriParcelRecord and pH in WaterQualityObserved, ambiguous between soil and water |
| `pixelCount` | atributo | extension-declarada | Count of valid pixels in an analysis, on EOProduct and AgriParcelZone; no equivalent in SDM SatelliteImagery |
| `plantingDate` | atributo | extension-declarada | Planting date of a crop cycle on AgriCrop; SDM plantingFrom is a recommended interval and AgriParcel lastPlantedAt is parcel-level, so none gives the date of a crop cycle |
| `pointCount` | atributo | extension-declarada | Number of sampled points of a SoilSurvey, or points of a point cloud on DigitalAsset; no SDM equivalent. Candidate for an SDM proposal |
| `potassiumOxideContent` | atributo | extension-declarada | K2O content of the applied product, % of product; same gap as nitrogenContent |
| `probabilityScore` | atributo | extension-declarada | Risk probability score (0 to 100) on Alert; SDM Alert has no equivalent |
| `rasterUrl` | atributo | extension-declarada | URL of the per-index GeoTIFF raster computed within an EOProduct; SDM productURL points to the whole source product, not to a per-index raster |
| `ref3DModel` | atributo | extension-declarada | Reference to a 3D model (glTF or GLB) of an asset on AgriParcel, AutonomousMobileRobot, ManufacturingMachine, AgriBuilding and AgriGreenhouse; SDM Device.mediaURL is generic media, not a 3D model |
| `refArticleSource` | atributo | sin-revisar | Not yet reviewed |
| `refDeviceProfile` | atributo | sin-revisar | Not yet reviewed |
| `refEntity` | atributo | extension-declarada | Platform extension — entity an Alert refers to (Relationship) |
| `refEntityType` | atributo | extension-declarada | Platform extension — type of the referenced entity |
| `refEquipment` | atributo | sin-revisar | Not yet reviewed |
| `refImplement` | atributo | sin-revisar | Not yet reviewed |
| `refParcel` | atributo | sin-revisar | Not yet reviewed |
| `refSoilSample` | atributo | sin-revisar | Not yet reviewed |
| `refSoilSurvey` | atributo | extension-declarada | Relationship from a SoilSamplingPoint to its SoilSurvey; no SDM equivalent |
| `refSourceOperation` | atributo | sin-revisar | Not yet reviewed |
| `refTenant` | atributo | sin-revisar | Not yet reviewed |
| `refTractor` | atributo | sin-revisar | Not yet reviewed |
| `refTrialSite` | atributo | sin-revisar | Not yet reviewed |
| `refVegetationIndex` | atributo | sin-revisar | Not yet reviewed |
| `refWeatherStation` | atributo | sin-revisar | Not yet reviewed |
| `regepa` | atributo | extension-declarada | Spanish REGEPA agricultural register code of an AgriFarm, for regulatory reporting; no SDM equivalent |
| `reliabilityStatus` | atributo | extension-declarada | Sensor reliability state (optimal, maintenance, degraded, error) on Device, AgriSensor and AgriDevice; SDM Device.deviceState is the generic operational state |
| `response` | atributo | extension-declarada | Response returned by a device to a DeviceCommand; no SDM equivalent |
| `rowCount` | atributo | extension-declarada | Number of rows of a vineyard asset on AgriParcel; no SDM equivalent |
| `samplingDate` | atributo | extension-declarada | Date a soil sample was taken, on SoilSamplingPoint and AgriSoilSample; no official attribute in the pinned SDM version |
| `seedingRate` | atributo | extension-declarada | Seeding rate applied, on AgriParcelOperation, DeviceMeasurement and AgriculturalImplement; absent from SDM AgriParcelOperation. Candidate for an SDM proposal |
| `sentAt` | atributo | extension-declarada | Timestamp at which a DeviceCommand was sent to the device; no SDM equivalent |
| `severity` | atributo | sin-revisar | Not yet reviewed |
| `sigpacReference` | atributo | extension-declarada | Spanish SIGPAC agricultural cadastral reference on SigpacEnclosure and AgriParcel; no SDM equivalent |
| `soilMoistureSub` | atributo | extension-declarada | Volumetric subsurface soil moisture (10 to 40 cm depth) on WeatherObserved; SDM soilMoistureVwc carries no depth |
| `soilMoistureTop` | atributo | extension-declarada | Volumetric topsoil moisture (0 to 10 cm depth) on WeatherObserved; SDM soilMoistureVwc carries no depth |
| `soilMoisture` | atributo | extension-declarada | Legacy soil moisture attribute on DeviceMeasurement, DeviceModel, Device and SoilProbe; soilMoisture is a controlledProperty value in SDM Device, while AgriParcelRecord has soilMoistureVwc |
| `soilProperty` | atributo | extension-declarada | Soil property represented by a derived raster, on SoilDerivedRaster; no SDM equivalent. Candidate for an SDM proposal |
| `soilType` | atributo | extension-declarada | WRB soil classification (for example Calcisol, Luvisol) on AgriParcel and TrialSite; SDM soilTextureType is USDA texture, a different classification |
| `sourceConfidence` | atributo | extension-declarada | Confidence of the value's provenance; no SDM equivalent |
| `sprayRate` | atributo | extension-declarada | Spray application rate on DeviceMeasurement and AgriculturalImplement; no SDM equivalent |
| `storageUri` | atributo | extension-declarada | Internal object storage URI of the GeoTIFF of a SoilDerivedRaster; SDM productURL belongs to EOProduct |
| `surveyType` | atributo | extension-declarada | Modality of a soil sampling campaign (lab, em, nir, auger) on SoilSurvey; no SDM equivalent. Candidate for an SDM proposal |
| `tankLevel` | atributo | extension-declarada | Tank level of an implement on DeviceMeasurement and AgriculturalImplement; SDM Device.fillingLevel is only a controlledProperty value, not an attribute |
| `targetDeviceId` | atributo | extension-declarada | Identifier of the target device of a DeviceCommand; no SDM equivalent |
| `tempCurrent` | atributo | extension-declarada | Current hourly temperature on WeatherObserved, kept apart from the daily temperature, tempMin and tempMax; SDM WeatherObserved.temperature has no separate current-hour value |
| `tenantId` | atributo | extension-declarada | Multitenancy identifier on AgriFarm, AgriParcel, SigpacEnclosure and ElevationSource; no SDM equivalent |
| `terrainAspect` | atributo | extension-declarada | Mean topographic aspect of a parcel in degrees (0 to 360) on AgriParcel; absent from SDM AgriParcel. Candidate for an SDM proposal |
| `terrainSlope` | atributo | extension-declarada | Mean topographic slope of a parcel on AgriParcel; absent from SDM AgriParcel. Candidate for an SDM proposal |
| `timeZone` | atributo | extension-declarada | IANA time zone of the parcel, resolved from its location; SDM AgriParcel has no time-zone attribute, and consumers need the parcel's local day |
| `treeCount` | atributo | extension-declarada | Number of trees on AgriParcel, OliveGrove and DigitalAsset; no SDM equivalent |
| `uncertainty` | atributo | extension-declarada | Interpolation uncertainty (0 to 1) on SoilDerivedRaster; no SDM equivalent. Candidate for an SDM proposal |
| `usesEquipment` | atributo | extension-declarada | Relationship from an AgriParcelOperation to the equipment used; no SDM equivalent in Agrifood |
| `usesImplement` | atributo | extension-declarada | Relationship from an AgriParcelOperation to the implement used; no SDM equivalent in Agrifood |
| `usesTractor` | atributo | extension-declarada | Relationship from an AgriParcelOperation to the tractor used; no SDM equivalent in Agrifood |
| `variety` | atributo | extension-declarada | Plant cultivar or variety on AgriCrop, AgriParcelOperation and CropHealthAssessment; absent from the pinned SDM AgriCrop. Candidate for an SDM proposal |
| `waterBalance` | atributo | extension-declarada | Soil water balance derived per parcel; no SDM equivalent |
| `wiltingPoint` | atributo | extension-declarada | Permanent wilting point of soil (m3 per m3) on AgriSoil, AgriSoilExtended and AgriParcel; absent from SDM AgriSoil. Candidate for an SDM proposal |
| `windGusts` | atributo | sin-revisar | Not yet reviewed |
| `windSpeedMax` | atributo | extension-declarada | Daily maximum of the hourly mean wind speed on WeatherObserved and DeviceMeasurement; SDM windSpeed is an instantaneous or mean speed |
| `windSpeed` | atributo | sin-revisar | Not yet reviewed |
| `zinc` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `zoneLabel` | atributo | propuesta-sdm | Attribute of AgriManagementZone (smart-data-models/incubated#283) |
| `zoneType` | atributo | extension-declarada | AgriParcelZone: kind of management zone (e.g. terrain-derived class); not modelled in SDM |
| `zoneVersion` | atributo | extension-declarada | AgriParcelZone: version of the zoning that produced the zone; not modelled in SDM |
| `zoneRank` | atributo | extension-declarada | AgriParcelZone: ordinal rank of the zone within its parcel; not modelled in SDM |
| `zoneId` | atributo | extension-declarada | AgriParcelZone: identifier of the zone within its parcel; not modelled in SDM |
| `areaHa` | atributo | extension-declarada | AgriParcelZone: zone area in hectares; not modelled in SDM |
| `centroid` | atributo | extension-declarada | AgriParcelZone: zone centroid point; not modelled in SDM |
| `sensorNearby` | atributo | extension-declarada | AgriParcelZone: reference to a sensor close to the zone; not modelled in SDM |
| `solarRadiationWm2` | atributo | extension-declarada | AgriParcelZone: mean solar radiation over the zone in W/m2; not modelled in SDM |
| `frostRisk` | atributo | extension-declarada | AgriParcelZone: terrain-derived frost exposure class of the zone; not modelled in SDM |
| `zoningLayers` | atributo | extension-declarada | AgriParcelZone: input layers used to compute the zoning; not modelled in SDM |
| `validPixelFraction` | atributo | extension-declarada | EOProduct: fraction of valid pixels in the scene; not modelled in SDM |
| `inputFidelity` | atributo | extension-declarada | CropHealthZoneAssessment: fidelity level of the inputs used for the zone; not modelled in SDM |
| `twiMean` | atributo | extension-declarada | CropHealthZoneAssessment: mean topographic wetness index of the zone; not modelled in SDM |
| `wetFraction` | atributo | extension-declarada | CropHealthZoneAssessment: fraction of the zone classified as wet; not modelled in SDM |
| `wetnessClass` | atributo | extension-declarada | CropHealthZoneAssessment: wetness class of the zone; not modelled in SDM |
| `worstZoneId` | atributo | extension-declarada | CropHealthAssessment: identifier of the most stressed zone; not modelled in SDM |
| `worstZoneRank` | atributo | extension-declarada | CropHealthAssessment: rank of the most stressed zone; not modelled in SDM |
| `zoneSpread` | atributo | extension-declarada | CropHealthAssessment: spread of the stress indicator across zones; not modelled in SDM |
| `twiP90` | atributo | extension-declarada | Hydrology zonal stats: 90th percentile of the topographic wetness index; not modelled in SDM |
| `flowAccumMax` | atributo | extension-declarada | Hydrology zonal stats: maximum flow accumulation in the zone; not modelled in SDM |
| `zoningMethod` | atributo | propuesta-sdm | Attribute of AgriManagementZone (smart-data-models/incubated#283) |

## Value vocabularies

Closed value sets of declared extensions, for any module that reads them.

- **`irrigationRegime`** (AgriParcel and AgriCrop): `rainfed` | `irrigated`. Writers before
  2026-10-13 stored the Spanish words `secano` / `regadío`; readers should still map those to the
  two values above. Translated labels are a UI concern, never stored.

- **`measurementType`** (DeviceMeasurement, official SDM Device term, not an extension):
  `instant` | `mean` | `min` | `max` | `stddev` | `last` | `sum`. Always written. `instant` is a
  single reading; the others are window statistics of the channel. In a DeviceMeasurement,
  `controlledProperty` is the catalogue property name, `name` is the channel (the storage key),
  and `measurementType` is the statistic.
