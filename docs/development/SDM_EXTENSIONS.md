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
| `activeLime` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `actualPlantingDate` | atributo | extension-declarada | Crop-cycle start recorded by a completed field operation; SDM AgriCrop has no instance-level actual date |
| `actualTerminationDate` | atributo | extension-declarada | Crop-cycle end recorded by a completed harvest or termination operation; no SDM equivalent |
| `AgriCropDeclaration` | entidad | sin-revisar | Not yet reviewed |
| `AgriCropObservation` | entidad | extension-declarada | Platform extension of SDM AgriCrop (which lacks observation/image capture semantics) |
| `AgriCropSeason` | entidad | sin-revisar | Not yet reviewed |
| `AgriDevice` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `AgriEcoRegime` | entidad | sin-revisar | Not yet reviewed |
| `AgriEnergyTracker` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `AgriEquipment` | entidad | extension-declarada | Platform extension — no SDM type exists for generic agricultural equipment |
| `AgriFertilizationPlan` | entidad | sin-revisar | Not yet reviewed |
| `AgriHarvest` | entidad | sin-revisar | Not yet reviewed |
| `AgriIrrigation` | entidad | sin-revisar | Not yet reviewed |
| `AgriOperation` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `AgriParcelZone` | entidad | sin-revisar | Not yet reviewed |
| `AgriPlant` | entidad | propuesta-sdm | SDM-006 (smart-data-models/incubated#283) |
| `AgriPlantSample` | entidad | propuesta-sdm | SDM-007 (smart-data-models/incubated#283) |
| `AgriRobot` | entidad | extension-declarada | Alias for AgriculturalRobot — both resolve to nkz:AgriculturalRobot |
| `AgriSensor` | entidad | extension-declarada | Platform extension — SAREF4AGRI has no AgriSensor class (only specific sensor types like Pluviometer, Thermome |
| `AgriSoilCharacterization` | entidad | sin-revisar | Not yet reviewed |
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
| `BaselineScenario` | entidad | sin-revisar | Not yet reviewed |
| `boron` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `bulkDensity` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `calcium` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `canopyDiameter` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `CarbonAssessment` | entidad | sin-revisar | Not yet reviewed |
| `carbonates` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `CarbonCalculationRun` | entidad | sin-revisar | Not yet reviewed |
| `CarbonStock` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `cec` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `channelOverrides` | atributo | extension-declarada | Per-channel feature or context that differs from the device default; SDM Device has no per-channel model |
| `chloride` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `clay` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `coarseFragments` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `CompostRecipe` | entidad | sin-revisar | Not yet reviewed |
| `copper` | atributo | propuesta-sdm | Attribute of AgriPlantSample (smart-data-models/incubated#283) |
| `CropAdvisory` | entidad | sin-revisar | Not yet reviewed |
| `CropHealthAssessment` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `CropHealthZoneAssessment` | entidad | sin-revisar | Not yet reviewed |
| `cropLifecycle` | atributo | extension-declarada | Annual or perennial, decides the degree-day accumulation window; not modelled in SDM |
| `cropManagement` | atributo | extension-declarada | Organic or conventional production of one crop cycle, on its sowing operation; not modelled in SDM |
| `cropRole` | atributo | extension-declarada | Role of a crop cycle in a rotation (main, cover, catch crop); not modelled in SDM |
| `cropSeason` | atributo | extension-declarada | Crop-plan season label grouping planned cycles; not modelled in SDM |
| `cropSegmentSeq` | atributo | extension-declarada | Order of a planned cycle within its crop-plan season; not modelled in SDM |
| `DataProcessingJob` | entidad | sin-revisar | Not yet reviewed |
| `dateAnalysed` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `datePlanted` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `dateSampled` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `dateZoned` | atributo | propuesta-sdm | Attribute of AgriManagementZone (smart-data-models/incubated#283) |
| `deploymentId` | atributo | extension-declarada | Id of the device's current deployment, linking it to its versioned installation history; not modelled in SDM |
| `DeviceCommand` | entidad | extension-declarada | Platform extension — MQTT device command tracking |
| `DeviceProfile` | entidad | sin-revisar | Not yet reviewed |
| `DigitalAsset` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `DiseaseRiskAssessment` | entidad | extension-declarada | Platform extension — no SDM equivalent |
| `electricalConductivity` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `ElevationSource` | entidad | sin-revisar | Not yet reviewed |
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

| `ProjectScenario` | entidad | sin-revisar | Not yet reviewed |
| `relativeHumidityMax` | atributo | extension-declarada | Window statistic of relativeHumidity (DaTaK) |
| `relativeHumidityMin` | atributo | extension-declarada | Window statistic of relativeHumidity (DaTaK) |
| `relativeHumidityStdDev` | atributo | extension-declarada | Window statistic of relativeHumidity (DaTaK) |
| `rowNumber` | atributo | propuesta-sdm | Attribute of AgriPlant (smart-data-models/incubated#283) |
| `sampleCode` | atributo | propuesta-sdm | Attribute of AgriPlantSample, AgriSoilSample (smart-data-models/incubated#283) |
| `sand` | atributo | propuesta-sdm | Attribute of AgriSoilSample (smart-data-models/incubated#283) |
| `SatelliteImageObservation` | entidad | extension-declarada | Platform extension — no SAREF4AGRI equivalent |
| `SigpacEnclosure` | entidad | sin-revisar | Not yet reviewed |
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
| `altitude` | atributo | sin-revisar | Not yet reviewed |
| `aplicador` | atributo | sin-revisar | Not yet reviewed |
| `area` | atributo | sin-revisar | Not yet reviewed |
| `assetFormat` | atributo | sin-revisar | Not yet reviewed |
| `assetHash` | atributo | sin-revisar | Not yet reviewed |
| `assetUrl` | atributo | sin-revisar | Not yet reviewed |
| `awc` | atributo | sin-revisar | Not yet reviewed |
| `belongsTo` | atributo | sin-revisar | Not yet reviewed |
| `boundingBox` | entidad | sin-revisar | Not yet reviewed |
| `calibrationConfig` | atributo | sin-revisar | Not yet reviewed |
| `calidadCosecha` | atributo | sin-revisar | Not yet reviewed |
| `campaignYear` | atributo | sin-revisar | Not yet reviewed |
| `category` | atributo | extension-declarada | SDM ManufacturingMachine does not declare this property; used to discriminate tractor / implement / robot / harvester. Harvester (self-propelled combine) added because the official catalogue offers no canonical type for harvesting machinery, and operation-level telemetry (yield, fuelConsumption, areaWorked, grainLosses, workQuality) appears in no published SDM schema. Already consumed by gis-routing. |
| `cifEntidadHabilitada` | atributo | sin-revisar | Not yet reviewed |
| `commandType` | atributo | sin-revisar | Not yet reviewed |
| `compressionType` | atributo | sin-revisar | Not yet reviewed |
| `confidence` | atributo | extension-declarada | Platform extension — model confidence on the emitted Alert |
| `connectivityStatus` | atributo | sin-revisar | Not yet reviewed |
| `contenidoN` | atributo | sin-revisar | Not yet reviewed |
| `contenidoP` | atributo | sin-revisar | Not yet reviewed |
| `cropType` | atributo | sin-revisar | Not yet reviewed |
| `currentMoisture` | atributo | sin-revisar | Not yet reviewed |
| `currentTask` | atributo | sin-revisar | Not yet reviewed |
| `dataFidelity` | atributo | extension-declarada | Platform extension — provenance tier (iot / parcel_weather / regional_proxy) of the data feeding the assessment |
| `dataSource` | atributo | sin-revisar | Not yet reviewed |
| `dataSources` | atributo | extension-declarada | Provenance list; SDM has no multi-source provenance attribute (singular `dataSource` predates it) |
| `declaredArea` | atributo | sin-revisar | Not yet reviewed |
| `declaredCrop` | atributo | sin-revisar | Not yet reviewed |
| `deficitMm` | atributo | sin-revisar | Not yet reviewed |
| `deltaT` | atributo | sin-revisar | Not yet reviewed |
| `derivedFrom` | atributo | sin-revisar | Not yet reviewed |
| `destinoCosecha` | atributo | sin-revisar | Not yet reviewed |
| `dosisAbono` | atributo | sin-revisar | Not yet reviewed |
| `dosisAplicada` | atributo | sin-revisar | Not yet reviewed |
| `dosisFertilizante` | atributo | sin-revisar | Not yet reviewed |
| `ecoregimenTipo` | atributo | sin-revisar | Not yet reviewed |
| `eligibleArea` | atributo | sin-revisar | Not yet reviewed |
| `engineHours` | atributo | sin-revisar | Not yet reviewed |
| `engineSpeed` | atributo | sin-revisar | Not yet reviewed |
| `equipoAplicacion` | atributo | sin-revisar | Not yet reviewed |
| `et0` | atributo | extension-declarada | FAO-56 reference evapotranspiration; absent from SDM dataModel.Weather |
| `evaluatedBy` | atributo | sin-revisar | Not yet reviewed |
| `evaluationData` | atributo | sin-revisar | Not yet reviewed |
| `evaluationVersion` | atributo | sin-revisar | Not yet reviewed |
| `eviMax` | atributo | sin-revisar | Not yet reviewed |
| `eviMean` | atributo | sin-revisar | Not yet reviewed |
| `eviMin` | atributo | sin-revisar | Not yet reviewed |
| `eviStdDev` | atributo | sin-revisar | Not yet reviewed |
| `executedAt` | atributo | sin-revisar | Not yet reviewed |
| `fertilizerComposition` | atributo | extension-declarada | Free-text N-P-K grade of the applied fertilizer as written in the field notebook; no SDM equivalent on AgriParcelOperation |
| `fertilizerRate` | atributo | extension-declarada | Applied product rate per hectare on a fertilization operation; SDM AgriParcelOperation only has a total quantity |
| `fertilizerType` | atributo | extension-declarada | Product or type name on a fertilization operation; SDM links a product entity instead (hasAgriProductType) |
| `fieldCapacity` | atributo | sin-revisar | Not yet reviewed |
| `forecast7d` | atributo | sin-revisar | Not yet reviewed |
| `fuelLevel` | atributo | sin-revisar | Not yet reviewed |
| `gddAccumulated` | atributo | sin-revisar | Not yet reviewed |
| `gndviMax` | atributo | sin-revisar | Not yet reviewed |
| `gndviMean` | atributo | sin-revisar | Not yet reviewed |
| `gndviMin` | atributo | sin-revisar | Not yet reviewed |
| `gndviStdDev` | atributo | sin-revisar | Not yet reviewed |
| `harvestDate` | atributo | sin-revisar | Not yet reviewed |
| `harvestedWeight` | atributo | extension-declarada | Fresh weight harvested by a harvesting operation; SDM AgriParcelOperation only has a generic total quantity |
| `hasAgriCropDeclaration` | entidad | sin-revisar | Not yet reviewed |
| `hasAgriFarm` | entidad | sin-revisar | Not yet reviewed |
| `hasArticleSource` | atributo | sin-revisar | Not yet reviewed |
| `hasDeviceProfile` | atributo | sin-revisar | Not yet reviewed |
| `hasSigpacEnclosure` | entidad | sin-revisar | Not yet reviewed |
| `hasSoilSample` | atributo | sin-revisar | Not yet reviewed |
| `hasSoilSurvey` | atributo | sin-revisar | Not yet reviewed |
| `hasTrialSite` | atributo | sin-revisar | Not yet reviewed |
| `hasVegetationIndex` | atributo | sin-revisar | Not yet reviewed |
| `heading` | atributo | sin-revisar | Not yet reviewed |
| `healthConfig` | atributo | sin-revisar | Not yet reviewed |
| `horaAplicacion` | atributo | sin-revisar | Not yet reviewed |
| `horizons` | atributo | sin-revisar | Not yet reviewed |
| `humidityCurrent` | atributo | sin-revisar | Not yet reviewed |
| `hydrologicGroup` | atributo | sin-revisar | Not yet reviewed |
| `icon` | entidad | sin-revisar | Not yet reviewed |
| `inputMethod` | atributo | sin-revisar | Not yet reviewed |
| `instrumentation` | atributo | sin-revisar | Not yet reviewed |
| `isSilenced` | atributo | sin-revisar | Not yet reviewed |
| `laboratoryReference` | atributo | sin-revisar | Not yet reviewed |
| `lastComputed` | atributo | sin-revisar | Not yet reviewed |
| `lastHeartbeat` | atributo | sin-revisar | Not yet reviewed |
| `leafWetness` | atributo | sin-revisar | Not yet reviewed |
| `locatedAt` | atributo | sin-revisar | Not yet reviewed |
| `materiaOrganica` | atributo | sin-revisar | Not yet reviewed |
| `maxBounds` | atributo | sin-revisar | Not yet reviewed |
| `minBounds` | atributo | sin-revisar | Not yet reviewed |
| `modelMatrix` | entidad | sin-revisar | Not yet reviewed |
| `modelRotation` | atributo | sin-revisar | Not yet reviewed |
| `modelScale` | atributo | sin-revisar | Not yet reviewed |
| `moisture` | atributo | sin-revisar | Not yet reviewed |
| `mqttTopic` | atributo | sin-revisar | Not yet reviewed |
| `municipalityCode` | atributo | extension-declarada | INE municipality code; SDM `address.addressLocality` carries a name, not a code |
| `ndreMax` | atributo | sin-revisar | Not yet reviewed |
| `ndreMean` | atributo | sin-revisar | Not yet reviewed |
| `ndreMin` | atributo | sin-revisar | Not yet reviewed |
| `ndreStdDev` | atributo | sin-revisar | Not yet reviewed |
| `ndviMax` | atributo | sin-revisar | Not yet reviewed |
| `ndviMean` | atributo | sin-revisar | Not yet reviewed |
| `ndviMin` | atributo | sin-revisar | Not yet reviewed |
| `ndviStdDev` | atributo | sin-revisar | Not yet reviewed |
| `ndwiMax` | atributo | sin-revisar | Not yet reviewed |
| `ndwiMean` | atributo | sin-revisar | Not yet reviewed |
| `ndwiMin` | atributo | sin-revisar | Not yet reviewed |
| `ndwiStdDev` | atributo | sin-revisar | Not yet reviewed |
| `nitrogenContent` | atributo | extension-declarada | N content of the applied product, % of product; SDM AgriParcelOperation has none and AgriFertilize nests it in an opaque subtype array |
| `nitrogenForm` | atributo | extension-declarada | Form of the applied N (ureic, ammoniacal, nitric, organic, mixed), which fertilization rules depend on; not modelled in SDM |
| `observes` | atributo | sin-revisar | Not yet reviewed |
| `operationType` | atributo | sin-revisar | Not yet reviewed |
| `organicFertilizer` | atributo | extension-declarada | Whether the applied fertilizer is organic; not modelled in SDM AgriParcelOperation |
| `parcelVersionId` | atributo | sin-revisar | Not yet reviewed |
| `parentId` | atributo | sin-revisar | Not yet reviewed |
| `payload` | atributo | sin-revisar | Not yet reviewed |
| `phosphorusPentoxideContent` | atributo | extension-declarada | P2O5 content of the applied product, % of product; same gap as nitrogenContent |
| `phSuelo` | atributo | sin-revisar | Not yet reviewed |
| `ph` | atributo | sin-revisar | Not yet reviewed |
| `pitch` | atributo | sin-revisar | Not yet reviewed |
| `pixelCount` | atributo | sin-revisar | Not yet reviewed |
| `plagaObjeto` | atributo | sin-revisar | Not yet reviewed |
| `plantingDate` | atributo | sin-revisar | Not yet reviewed |
| `pointCount` | atributo | sin-revisar | Not yet reviewed |
| `potassiumOxideContent` | atributo | extension-declarada | K2O content of the applied product, % of product; same gap as nitrogenContent |
| `probabilityScore` | atributo | sin-revisar | Not yet reviewed |
| `produccionCosecha` | atributo | sin-revisar | Not yet reviewed |
| `productoROPORef` | atributo | sin-revisar | Not yet reviewed |
| `rasterUrl` | atributo | sin-revisar | Not yet reviewed |
| `ref3DModel` | atributo | sin-revisar | Not yet reviewed |
| `refArticleSource` | atributo | sin-revisar | Not yet reviewed |
| `refDeviceProfile` | atributo | sin-revisar | Not yet reviewed |
| `refEntity` | atributo | extension-declarada | Platform extension — entity an Alert refers to (Relationship) |
| `refEntityType` | atributo | extension-declarada | Platform extension — type of the referenced entity |
| `refEquipment` | atributo | sin-revisar | Not yet reviewed |
| `refImplement` | atributo | sin-revisar | Not yet reviewed |
| `refParcel` | atributo | sin-revisar | Not yet reviewed |
| `refSoilSample` | atributo | sin-revisar | Not yet reviewed |
| `refSoilSurvey` | atributo | sin-revisar | Not yet reviewed |
| `refSourceOperation` | atributo | sin-revisar | Not yet reviewed |
| `refTenant` | atributo | sin-revisar | Not yet reviewed |
| `refTractor` | atributo | sin-revisar | Not yet reviewed |
| `refTrialSite` | atributo | sin-revisar | Not yet reviewed |
| `refVegetationIndex` | atributo | sin-revisar | Not yet reviewed |
| `refWeatherStation` | atributo | sin-revisar | Not yet reviewed |
| `regepa` | atributo | sin-revisar | Not yet reviewed |
| `reliabilityStatus` | atributo | sin-revisar | Not yet reviewed |
| `response` | atributo | sin-revisar | Not yet reviewed |
| `riskCode` | atributo | sin-revisar | Not yet reviewed |
| `roll` | atributo | sin-revisar | Not yet reviewed |
| `rowCount` | atributo | sin-revisar | Not yet reviewed |
| `samplingDate` | atributo | sin-revisar | Not yet reviewed |
| `saviMax` | atributo | sin-revisar | Not yet reviewed |
| `saviMean` | atributo | sin-revisar | Not yet reviewed |
| `saviMin` | atributo | sin-revisar | Not yet reviewed |
| `saviStdDev` | atributo | sin-revisar | Not yet reviewed |
| `seedingRate` | atributo | sin-revisar | Not yet reviewed |
| `sensorsinsolation` | atributo | sin-revisar | Not yet reviewed |
| `sentAt` | atributo | sin-revisar | Not yet reviewed |
| `severity` | atributo | sin-revisar | Not yet reviewed |
| `sigpacReference` | atributo | sin-revisar | Not yet reviewed |
| `sistemaRiego` | atributo | sin-revisar | Not yet reviewed |
| `soilMoistureSub` | atributo | sin-revisar | Not yet reviewed |
| `soilMoistureTop` | atributo | sin-revisar | Not yet reviewed |
| `soilMoisture` | atributo | sin-revisar | Not yet reviewed |
| `soilProperty` | atributo | sin-revisar | Not yet reviewed |
| `soilType` | atributo | sin-revisar | Not yet reviewed |
| `sourceConfidence` | atributo | extension-declarada | Confidence of the value's provenance; no SDM equivalent |
| `sprayRate` | atributo | sin-revisar | Not yet reviewed |
| `storageUri` | atributo | sin-revisar | Not yet reviewed |
| `surveyType` | atributo | sin-revisar | Not yet reviewed |
| `tankLevel` | atributo | sin-revisar | Not yet reviewed |
| `targetDeviceId` | atributo | sin-revisar | Not yet reviewed |
| `targetEntityId` | atributo | sin-revisar | Not yet reviewed |
| `targetEntityType` | atributo | sin-revisar | Not yet reviewed |
| `tempCurrent` | atributo | sin-revisar | Not yet reviewed |
| `tenantId` | atributo | sin-revisar | Not yet reviewed |
| `terrainAspect` | atributo | sin-revisar | Not yet reviewed |
| `terrainSlope` | atributo | sin-revisar | Not yet reviewed |
| `texturaSuelo` | atributo | sin-revisar | Not yet reviewed |
| `timeZone` | atributo | extension-declarada | IANA time zone of the parcel, resolved from its location; SDM AgriParcel has no time-zone attribute, and consumers need the parcel's local day |
| `tipoAbono` | atributo | sin-revisar | Not yet reviewed |
| `tipoFertilizante` | atributo | sin-revisar | Not yet reviewed |
| `treeCount` | atributo | sin-revisar | Not yet reviewed |
| `uncertainty` | atributo | sin-revisar | Not yet reviewed |
| `usesEquipment` | atributo | sin-revisar | Not yet reviewed |
| `usesImplement` | atributo | sin-revisar | Not yet reviewed |
| `usesTractor` | atributo | sin-revisar | Not yet reviewed |
| `variety` | atributo | sin-revisar | Not yet reviewed |
| `visualRepresentation` | entidad | sin-revisar | Not yet reviewed |
| `volumenRiego` | atributo | sin-revisar | Not yet reviewed |
| `waterBalance` | atributo | extension-declarada | Soil water balance derived per parcel; no SDM equivalent |
| `wiltingPoint` | atributo | sin-revisar | Not yet reviewed |
| `windGusts` | atributo | sin-revisar | Not yet reviewed |
| `windSpeedMax` | atributo | sin-revisar | Not yet reviewed |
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
