#include "CityNavMaterials.h"

#include "Components/MeshComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/Texture.h"
#include "Engine/Texture2D.h"
#include "Engine/TextureCube.h"
#include "Materials/Material.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Materials/MaterialExpressionAppendVector.h"
#include "Materials/MaterialExpressionCameraPositionWS.h"
#include "Materials/MaterialExpressionComponentMask.h"
#include "Materials/MaterialExpressionConstant3Vector.h"
#include "Materials/MaterialExpressionCustom.h"
#include "Materials/MaterialExpressionFresnel.h"
#include "Materials/MaterialExpressionLinearInterpolate.h"
#include "Materials/MaterialExpressionMultiply.h"
#include "Materials/MaterialExpressionObjectPositionWS.h"
#include "Materials/MaterialExpressionPerInstanceCustomData.h"
#include "Materials/MaterialExpressionPreviousFrameSwitch.h"
#include "Materials/MaterialExpressionScalarParameter.h"
#include "Materials/MaterialExpressionTextureCoordinate.h"
#include "Materials/MaterialExpressionTextureSampleParameter2D.h"
#include "Materials/MaterialExpressionTextureSampleParameterCube.h"
#include "Materials/MaterialExpressionVectorParameter.h"
#include "Materials/MaterialExpressionVertexNormalWS.h"
#include "Materials/MaterialExpressionWorldPosition.h"
#include "USDStageActor.h"

namespace
{
template<typename T>
T* Expression(UMaterial* Material)
{
    T* Result = NewObject<T>(Material);
    Material->GetExpressionCollection().AddExpression(Result);
    return Result;
}

UMaterialExpressionScalarParameter* Scalar(UMaterial* Material, const TCHAR* Name, float Value)
{
    auto* Result = Expression<UMaterialExpressionScalarParameter>(Material);
    Result->ParameterName = Name;
    Result->DefaultValue = Value;
    return Result;
}

UMaterialExpressionVectorParameter* VectorParam(UMaterial* Material, const TCHAR* Name, const FLinearColor& Value)
{
    auto* Result = Expression<UMaterialExpressionVectorParameter>(Material);
    Result->ParameterName = Name;
    Result->DefaultValue = Value;
    return Result;
}

UMaterialExpressionMultiply* Multiply(UMaterial* Material, UMaterialExpression* A, UMaterialExpression* B)
{
    auto* Result = Expression<UMaterialExpressionMultiply>(Material);
    Result->A.Connect(0, A);
    Result->B.Connect(0, B);
    return Result;
}

UMaterialExpressionCustom* CustomNode(UMaterial* Material, ECustomMaterialOutputType OutputType, const TCHAR* Code,
    std::initializer_list<TPair<const TCHAR*, UMaterialExpression*>> Inputs)
{
    auto* Node = Expression<UMaterialExpressionCustom>(Material);
    Node->Inputs.Reset();
    Node->OutputType = OutputType;
    Node->Code = Code;
    for (const auto& Entry : Inputs)
    {
        FCustomInput Field;
        Field.InputName = Entry.Key;
        Field.Input.Connect(0, Entry.Value);
        Node->Inputs.Add(Field);
    }
    return Node;
}

UMaterialExpressionTextureSampleParameter2D* Texture(UMaterial* Material, UMaterialInterface* Source,
    const TCHAR* Name, EMaterialSamplerType Sampler)
{
    UTexture* Value = nullptr;
    if (Source)
    {
        Source->GetTextureParameterValue(FMaterialParameterInfo(Name), Value);
    }
    auto* Result = Expression<UMaterialExpressionTextureSampleParameter2D>(Material);
    Result->ParameterName = Name;
    Result->Texture = Value;
    Result->SamplerType = Sampler;
    if (Sampler != SAMPLERTYPE_LinearColor)
    {
        auto* UV0 = Expression<UMaterialExpressionTextureCoordinate>(Material);
        auto* UV1 = Expression<UMaterialExpressionTextureCoordinate>(Material);
        UV1->CoordinateIndex = 1;
        auto* UV = Expression<UMaterialExpressionLinearInterpolate>(Material);
        UV->A.Connect(0, UV0);
        UV->B.Connect(0, UV1);
        FString Channel(Name);
        Channel.RemoveFromEnd(TEXT("Texture"));
        UV->Alpha.Connect(0, Scalar(Material, *(Channel + TEXT("UVIndex")), 0));
        Result->Coordinates.Connect(0, UV);
    }
    return Result;
}

UMaterial* CreatePavingMaster(UMaterialInterface* Source)
{
    // Unified physical road / sidewalk / brick paving master:
    // - Macro world-space variation eliminates tile grid repetition
    // - Physical wetness darkening + crisp organic reflective puddles + raindrop ripples
    // - Organic patchy snow accumulation with damp dark slush edges
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    Material->SetUsageByFlag(MATUSAGE_Nanite, true);
    auto* Data = Material->GetEditorOnlyData();

    auto* Color = Texture(Material, Source, TEXT("BaseColorTexture"), SAMPLERTYPE_Color);
    auto* Normal = Texture(Material, Source, TEXT("NormalTexture"), SAMPLERTYPE_Normal);
    auto* Tint = VectorParam(Material, TEXT("SurfaceTint"), FLinearColor::White);
    auto* World = Expression<UMaterialExpressionWorldPosition>(Material);
    auto* Wetness = Scalar(Material, TEXT("Wetness"), 0.0f);
    auto* PuddleCoverage = Scalar(Material, TEXT("PuddleCoverage"), 0.0f);
    auto* RainIntensity = Scalar(Material, TEXT("RainIntensity"), 0.0f);
    auto* SnowWeight = Scalar(Material, TEXT("SnowWeight"), 0.0f);
    auto* RoughLow = Scalar(Material, TEXT("RoughnessLow"), 0.55f);
    auto* RoughHigh = Scalar(Material, TEXT("RoughnessHigh"), 0.85f);
    auto* TimeParam = Scalar(Material, TEXT("WeatherTime"), 0.0f);

    // Multi-frequency procedural world-space field (x=macro breakup, y=puddle mask, z=snow mask, w=slush rim)
    auto* Field = CustomNode(Material, CMOT_Float4,
        TEXT("float2 p = World.xy * 0.01;\n")
        TEXT("float n1 = sin(p.x*0.31 + p.y*0.19) * cos(p.y*0.27 - p.x*0.17);\n")
        TEXT("float n2 = sin(p.x*0.83 - p.y*0.67 + n1*1.7) * cos(p.x*0.59 + p.y*0.91);\n")
        TEXT("float n3 = sin(p.x*2.13 + p.y*1.79 + n2*1.3) * cos(p.y*2.41 - p.x*1.63);\n")
        TEXT("float n4 = sin(p.x*7.41 - p.y*6.13 + n3*2.1) * cos(p.y*8.27 + p.x*5.89);\n")
        TEXT("float fbm = 0.5 + 0.28*n1 + 0.16*n2 + 0.09*n3;\n")
        TEXT("float macro = 0.71 + 0.48 * saturate(fbm + 0.12*n4 + 0.065*n3);\n")
        TEXT("float pThr = 1.0 - saturate(PuddleCov) * 0.72;\n")
        TEXT("float puddle = saturate(Wet) * smoothstep(pThr - 0.10, pThr + 0.08, fbm);\n")
        TEXT("float crevice = saturate(length(Norm.xy) * 1.4);\n")
        TEXT("float sNoise = 0.5 + 0.26*n1 - 0.15*n2 + 0.13*n3 + 0.09*n4 + 0.12*crevice;\n")
        TEXT("float sThr = 1.08 - saturate(Snow) * 0.90;\n")
        TEXT("float snowMask = saturate(Snow) > 0.01 ? smoothstep(sThr - 0.055, sThr + 0.045, sNoise) : 0.0;\n")
        TEXT("float slush = saturate(Snow) > 0.01 ? smoothstep(sThr - 0.16, sThr - 0.02, sNoise) * (1.0 - snowMask) : 0.0;\n")
        TEXT("return float4(macro, puddle, snowMask, slush);"),
        {{TEXT("World"), World}, {TEXT("Norm"), Normal}, {TEXT("Wet"), Wetness}, {TEXT("PuddleCov"), PuddleCoverage}, {TEXT("Snow"), SnowWeight}});

    auto* BaseOut = CustomNode(Material, CMOT_Float3,
        TEXT("float pit = saturate(dot(Norm.xy, Norm.xy) * 7.0);\n")
        TEXT("float3 c = Color * Tint * Field.x * (1.0 - 0.26 * pit);\n")
        TEXT("c *= lerp(float3(0.95,0.93,0.90), float3(1.0,1.015,1.03), saturate((Field.x-0.80)*3.0));\n")
        TEXT("float damp = saturate(Wet * 0.82 + Field.y * 0.35 + Field.w * 0.7);\n")
        TEXT("float3 wetCol = c * lerp(1.0, 0.42, damp);\n")
        TEXT("wetCol = lerp(wetCol, wetCol * 0.78, Field.y);\n")
        TEXT("float3 snowCol = float3(0.84, 0.88, 0.94) * (0.94 + 0.08 * Field.x);\n")
        TEXT("return lerp(wetCol, snowCol, Field.z);"),
        {{TEXT("Color"), Color}, {TEXT("Tint"), Tint}, {TEXT("Field"), Field}, {TEXT("Wet"), Wetness},
         {TEXT("Norm"), Normal}});

    auto* RoughOut = CustomNode(Material, CMOT_Float1,
        TEXT("float baseR = lerp(RLow, RHigh, saturate((Field.x - 0.71) / 0.48));\n")
        TEXT("float dampR = lerp(baseR, min(baseR, 0.28), saturate(Wet + Field.w * 0.7));\n")
        TEXT("float puddleR = lerp(dampR, 0.025, Field.y);\n")
        TEXT("return lerp(puddleR, 0.56, Field.z);"),
        {{TEXT("Field"), Field}, {TEXT("RLow"), RoughLow}, {TEXT("RHigh"), RoughHigh}, {TEXT("Wet"), Wetness}});

    auto* SpecOut = CustomNode(Material, CMOT_Float1,
        TEXT("return lerp(lerp(0.45, 0.62, saturate(Wet)), 0.78, Field.y);"),
        {{TEXT("Field"), Field}, {TEXT("Wet"), Wetness}});

    auto* NormalOut = CustomNode(Material, CMOT_Float3,
        TEXT("float3 flatN = float3(0, 0, 1);\n")
        TEXT("float3 ripN = flatN;\n")
        TEXT("if (Rain > 0.05 && Field.y > 0.15) {\n")
        TEXT("  float2 cell = floor(World.xy * 0.028);\n")
        TEXT("  float2 loc = frac(World.xy * 0.028) - 0.5;\n")
        TEXT("  float rnd = frac(sin(dot(cell, float2(127.1, 311.7))) * 43758.5453);\n")
        TEXT("  float phase = frac(Time * 1.45 + rnd);\n")
        TEXT("  float dist = length(loc);\n")
        TEXT("  float ring = sin((dist - phase * 0.45) * 48.0) * exp(-dist * 7.0) * (1.0 - phase) * saturate(Rain);\n")
        TEXT("  ripN = normalize(float3(loc.x * ring * 0.35, loc.y * ring * 0.35, 1.0));\n")
        TEXT("}\n")
        TEXT("float3 nWet = normalize(lerp(Norm, ripN, Field.y * 0.94));\n")
        TEXT("return normalize(lerp(nWet, float3(Norm.xy * 0.25, 1.0), Field.z));"),
        {{TEXT("Norm"), Normal}, {TEXT("Field"), Field}, {TEXT("World"), World},
         {TEXT("Rain"), RainIntensity}, {TEXT("Time"), TimeParam}});

    Data->BaseColor.Connect(0, BaseOut);
    Data->Roughness.Connect(0, RoughOut);
    Data->Specular.Connect(0, SpecOut);
    Data->Normal.Connect(0, NormalOut);
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateGrassMaster(UMaterialInterface* Source)
{
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    Material->SetUsageByFlag(MATUSAGE_Nanite, true);
    auto* Data = Material->GetEditorOnlyData();

    auto* Color = Texture(Material, Source, TEXT("BaseColorTexture"), SAMPLERTYPE_Color);
    auto* Normal = Texture(Material, Source, TEXT("NormalTexture"), SAMPLERTYPE_Normal);
    auto* World = Expression<UMaterialExpressionWorldPosition>(Material);
    auto* Wetness = Scalar(Material, TEXT("Wetness"), 0.0f);
    auto* SnowWeight = Scalar(Material, TEXT("SnowWeight"), 0.0f);

    auto* BaseOut = CustomNode(Material, CMOT_Float3,
        TEXT("float2 p = World.xy * 0.01;\n")
        TEXT("float m1 = sin(p.x*0.23 + p.y*0.17) * cos(p.y*0.29 - p.x*0.13);\n")
        TEXT("float m2 = sin(p.x*0.77 - p.y*0.61 + m1*1.4) * cos(p.x*0.53 + p.y*0.89);\n")
        TEXT("float m3 = sin(p.x*3.2 + p.y*4.1 + 5*m2) * cos(p.y*3.3 - p.x*2.9 + 4*m1);\n")
        TEXT("float v = saturate(0.5 + 0.30*m1 + 0.16*m2 + 0.08*m3);\n")
        TEXT("float y = dot(Color, float3(0.2126, 0.7152, 0.0722));\n")
        TEXT("float grit = saturate(abs(Norm.x) + abs(Norm.y));\n")
        TEXT("float straw = smoothstep(0.47, 1.1, v + 0.055*m3 + 0.21*grit + .32*(y-.27));\n")
        TEXT("float3 parkCol = lerp(float3(0.021,0.060,0.017), float3(0.114,0.124,0.044), straw);\n")
        TEXT("float3 lush = (parkCol*(0.46 + 2.55*y) + Color*float3(0.16,0.22,0.115)) * (0.65 + 0.54*v + 0.21*grit);\n")
        TEXT("lush *= lerp(1.0, 0.64, saturate(Wet));\n")
        TEXT("float sMask = Snow > 0.01 ? smoothstep(0.92 - saturate(Snow)*0.92, 1.00 - saturate(Snow)*0.84, v + 0.25*Snow) : 0.0;\n")
        TEXT("return lerp(lush, float3(0.86, 0.90, 0.96), sMask);"),
        {{TEXT("Color"), Color}, {TEXT("World"), World}, {TEXT("Wet"), Wetness}, {TEXT("Snow"), SnowWeight},
         {TEXT("Norm"), Normal}});

    auto* RoughOut = CustomNode(Material, CMOT_Float1,
        TEXT("return lerp(lerp(0.86, 0.45, saturate(Wet)), 0.62, saturate(Snow));"),
        {{TEXT("Wet"), Wetness}, {TEXT("Snow"), SnowWeight}});

    Data->BaseColor.Connect(0, BaseOut);
    Data->Normal.Connect(0, Normal);
    Data->Roughness.Connect(0, RoughOut);
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateWaterMaster()
{
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    auto* Data = Material->GetEditorOnlyData();

    auto* World = Expression<UMaterialExpressionWorldPosition>(Material);
    auto* TimeParam = Scalar(Material, TEXT("WeatherTime"), 0.0f);
    auto* BaseColor = Expression<UMaterialExpressionConstant3Vector>(Material);
    BaseColor->Constant = FLinearColor(0.014f, 0.044f, 0.062f);

    auto* WaveNormal = CustomNode(Material, CMOT_Float3,
        TEXT("float2 p = World.xy * 0.018;\n")
        TEXT("float t = Time * 1.15;\n")
        TEXT("float dx = cos(p.x*2.1 + p.y*1.3 + t)*0.032 + cos(p.x*4.7 - p.y*3.2 - t*1.4)*0.018;\n")
        TEXT("float dy = sin(p.y*2.4 - p.x*1.5 + t*0.9)*0.032 + sin(p.y*5.1 + p.x*2.8 + t*1.3)*0.018;\n")
        TEXT("return normalize(float3(dx, dy, 1.0));"),
        {{TEXT("World"), World}, {TEXT("Time"), TimeParam}});

    Data->BaseColor.Connect(0, BaseColor);
    Data->Normal.Connect(0, WaveNormal);
    Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), 0.035f));
    Data->Specular.Connect(0, Scalar(Material, TEXT("WaterSpecular"), 0.78f));
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateUrbanWallMaster(UMaterialInterface* Source)
{
    // Photoreal architectural facade master for Brick, Plaster, Stone, Concrete, Corrugated, RoofSlate:
    // - Subtle per-building hue/value harmony + macro weathering breakup
    // - Grounded street-level AO/splash grime near sidewalk (World.z 0..115cm)
    // - Rain wetness response & automatic upward-slope snow dusting on roofs/cornices/ledges!
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    Material->SetUsageByFlag(MATUSAGE_Nanite, true);
    auto* Data = Material->GetEditorOnlyData();

    auto* Color = Texture(Material, Source, TEXT("BaseColorTexture"), SAMPLERTYPE_Color);
    auto* Normal = Texture(Material, Source, TEXT("NormalTexture"), SAMPLERTYPE_Normal);
    auto* Tint = VectorParam(Material, TEXT("SurfaceTint"), FLinearColor::White);
    auto* World = Expression<UMaterialExpressionWorldPosition>(Material);
    auto* VNormal = Expression<UMaterialExpressionVertexNormalWS>(Material);
    auto* Wetness = Scalar(Material, TEXT("Wetness"), 0.0f);
    auto* SnowWeight = Scalar(Material, TEXT("SnowWeight"), 0.0f);
    auto* BaseRough = Scalar(Material, TEXT("SurfaceRoughness"), 0.80f);
    auto* BaseMetal = Scalar(Material, TEXT("SurfaceMetallic"), 0.0f);

    auto* BaseOut = CustomNode(Material, CMOT_Float3,
        TEXT("float2 p = World.xy * 0.01;\n")
        TEXT("float2 cell = floor(p / 9.5);\n")
        TEXT("float h = frac(sin(dot(cell, float2(12.9898, 78.233))) * 43758.5453);\n")
        TEXT("float3 varTint = lerp(float3(0.93, 0.94, 0.96), float3(1.07, 1.03, 0.97), h);\n")
        TEXT("float drip = saturate(0.5 + 0.31*sin(dot(p,float2(5.2,3.7))) + 0.18*sin(27.0*(p.x+p.y)));\n")
        TEXT("float grime = lerp(0.39 + 0.27 * drip, 1.0, smoothstep(0.0, 45.0 + 62.0*drip, World.z));\n")
        TEXT("float weather = 0.93 + 0.14 * saturate(0.5 + 0.35*sin(p.x*0.55 + World.z*0.008) * cos(p.y*0.49 - World.z*0.006));\n")
        TEXT("float3 c = Color * Tint * varTint * grime * weather;\n")
        TEXT("c *= lerp(1.0, 0.72, saturate(Wet) * lerp(1.0, 0.45, smoothstep(0.0, 220.0, World.z)));\n")
        TEXT("float upSnow = saturate(Snow) * smoothstep(0.58, 0.85, VNorm.z);\n")
        TEXT("return lerp(c, float3(0.86, 0.90, 0.95), upSnow * 0.92);"),
        {{TEXT("Color"), Color}, {TEXT("Tint"), Tint}, {TEXT("World"), World},
         {TEXT("VNorm"), VNormal}, {TEXT("Wet"), Wetness}, {TEXT("Snow"), SnowWeight}});

    auto* RoughOut = CustomNode(Material, CMOT_Float1,
        TEXT("float r = lerp(BaseR, max(0.28, BaseR * 0.52), saturate(Wet));\n")
        TEXT("float upSnow = saturate(Snow) * smoothstep(0.58, 0.85, VNorm.z);\n")
        TEXT("return lerp(r, 0.60, upSnow);"),
        {{TEXT("BaseR"), BaseRough}, {TEXT("Wet"), Wetness}, {TEXT("Snow"), SnowWeight}, {TEXT("VNorm"), VNormal}});

    Data->BaseColor.Connect(0, BaseOut);
    Data->Normal.Connect(0, Normal);
    Data->Roughness.Connect(0, RoughOut);
    Data->Metallic.Connect(0, BaseMetal);
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateArchGlassMaster()
{
    // Single-pass physical architectural glazing with crisp Lumen reflections,
    // subtle daytime blind/room variation, and organic per-window warm/cool night glow!
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    Material->SetUsageByFlag(MATUSAGE_Nanite, true);
    auto* Data = Material->GetEditorOnlyData();

    auto* Tint = VectorParam(Material, TEXT("SurfaceTint"), FLinearColor(0.032f, 0.050f, 0.064f));
    auto* NightGlow = Scalar(Material, TEXT("NightWindowGlow"), 0.0f);
    auto* OfficeMode = Scalar(Material, TEXT("OfficeMode"), 0.0f);

    auto* Pane = Expression<UMaterialExpressionTextureCoordinate>(Material);
    auto* FlatNormal = Expression<UMaterialExpressionConstant3Vector>(Material);
    FlatNormal->Constant = FLinearColor(0.0f, 0.0f, 1.0f);

    auto* BaseOut = CustomNode(Material, CMOT_Float3,
        // Urban glass stores a stable room ID in the integer part of U.
        TEXT("float h = frac(sin(floor(UV.x)*13.141) * 371.319);\n")
        TEXT("float2 loc = frac(UV);\n")
        TEXT("float shade = 1.0-smoothstep(.22+.5*h, .235+.5*h, loc.y);\n")
        TEXT("float slat = 0.78 + 0.22*cos(loc.y * 157.0);\n")
        TEXT("float curtain = smoothstep(.33, .44, abs(loc.x-.5)+.02*sin(loc.x*80.0));\n")
        TEXT("float cover = lerp(curtain, slat*shade, max(Office,step(.47,h)));\n")
        TEXT("float3 glass = Tint*(.49+1.34*h);\n")
        TEXT("return glass + cover*float3(.103,.096,.078)*step(.21,h);"),
        {{TEXT("UV"), Pane}, {TEXT("Tint"), Tint}, {TEXT("Office"), OfficeMode}});

    auto* EmissiveOut = CustomNode(Material, CMOT_Float3,
        TEXT("if (Glow <= 0.01) return float3(0,0,0);\n")
        TEXT("float h1 = frac(sin(floor(UV.x)*13.141)*371.319);\n")
        TEXT("float h2 = frac(h1*67.1);\n")
        TEXT("float2 loc = frac(UV);\n")
        TEXT("float lit = step(lerp(.47,.39,Office),h1);\n")
        TEXT("float ceiling = .35+.65*pow(1.0-loc.y,2);\n")
        TEXT("float folds = .89+.11*cos(loc.x*58.0);\n")
        TEXT("float3 warm = lerp(float3(1,.39,.13),float3(1,.76,.45),h2);\n")
        TEXT("float3 col = lerp(warm,float3(.65,.83,1),step(lerp(.92,.61,Office),h2));\n")
        TEXT("return col * lit * Glow * ceiling * folds * (.35 + .85*h2);"),
        {{TEXT("UV"), Pane}, {TEXT("Glow"), NightGlow}, {TEXT("Office"), OfficeMode}});

    Data->BaseColor.Connect(0, BaseOut);
    Data->EmissiveColor.Connect(0, EmissiveOut);
    Data->Normal.Connect(0, FlatNormal);
    Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), 0.055f));
    Data->Specular.Connect(0, Scalar(Material, TEXT("GlassSpecular"), 0.88f));
    Data->Metallic.Connect(0, Scalar(Material, TEXT("SurfaceMetallic"), 0.14f));
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateFoliageMaster(UMaterialInterface* Source)
{
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_TwoSidedFoliage);
    Material->BlendMode = BLEND_Masked;
    Material->TwoSided = true;
    Material->OpacityMaskClipValue = 0.38f;
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    Material->SetUsageByFlag(MATUSAGE_Nanite, true);
    auto* Data = Material->GetEditorOnlyData();

    auto* Color = Texture(Material, Source, TEXT("BaseColorTexture"), SAMPLERTYPE_Color);
    auto* Normal = Texture(Material, Source, TEXT("NormalTexture"), SAMPLERTYPE_Normal);
    auto* Tint = VectorParam(Material, TEXT("SurfaceTint"), FLinearColor::White);
    auto* World = Expression<UMaterialExpressionWorldPosition>(Material);
    auto* VNormal = Expression<UMaterialExpressionVertexNormalWS>(Material);
    auto* SnowWeight = Scalar(Material, TEXT("SnowWeight"), 0.0f);

    auto* BaseOut = CustomNode(Material, CMOT_Float3,
        TEXT("float h = frac(sin(dot(floor(World.xy * 0.004), float2(12.9898, 78.233))) * 43758.5453);\n")
        TEXT("float3 vary = lerp(float3(0.88, 0.96, 0.84), float3(1.08, 1.02, 0.86), h);\n")
        TEXT("float3 c = Color * Tint * vary;\n")
        TEXT("float frost = saturate(Snow) * smoothstep(0.25, 0.85, VNorm.z) * 0.72;\n")
        TEXT("return lerp(c, float3(0.85, 0.90, 0.96), frost);"),
        {{TEXT("Color"), Color}, {TEXT("Tint"), Tint}, {TEXT("World"), World},
         {TEXT("VNorm"), VNormal}, {TEXT("Snow"), SnowWeight}});

    auto* Mask = Expression<UMaterialExpressionCustom>(Material);
    Mask->Inputs.Reset();
    Mask->OutputType = CMOT_Float1;
    Mask->Code = TEXT("return lerp(Alpha, saturate(dot(Color,float3(0.2126,0.7152,0.0722))*12), FromLuminance);");
    for (const auto& Input : {
        TPair<const TCHAR*, UMaterialExpression*>(TEXT("Color"), Color),
        {TEXT("FromLuminance"), Scalar(Material, TEXT("LuminanceMask"), 0)}})
    {
        FCustomInput Field;
        Field.InputName = Input.Key;
        Field.Input.Connect(0, Input.Value);
        Mask->Inputs.Add(Field);
    }
    FCustomInput Alpha;
    Alpha.InputName = TEXT("Alpha");
    Alpha.Input.Connect(4, Color);
    Mask->Inputs.Add(Alpha);

    Data->BaseColor.Connect(0, BaseOut);
    Data->Normal.Connect(0, Normal);
    Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), 0.64f));
    Data->OpacityMask.Connect(0, Mask);
    Data->SubsurfaceColor.Connect(0, Multiply(Material, BaseOut, Scalar(Material, TEXT("Transmission"), 0.38f)));
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateBistroFacadeMaster(UMaterialInterface* Source)
{
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    Material->SetUsageByFlag(MATUSAGE_Nanite, true);
    auto* Data = Material->GetEditorOnlyData();

    auto* Color = Texture(Material, Source, TEXT("BaseColorTexture"), SAMPLERTYPE_Color);
    auto* Normal = Texture(Material, Source, TEXT("NormalTexture"), SAMPLERTYPE_Normal);
    auto* Palette = CustomNode(Material, CMOT_Float3,
        TEXT("float h=frac(sin(dot(floor(Center.xy*0.01),float2(12.9898,78.233)))*43758.5453);\n")
        TEXT("float3 tint=h<0.25?float3(1.12,1.10,1.04):h<0.5?float3(0.85,0.96,1.05):h<0.75?float3(1.02,0.88,0.76):float3(0.75,0.86,0.78);\n")
        TEXT("float y=dot(Color,float3(0.2126,0.7152,0.0722));\n")
        TEXT("return lerp(Color,y.xxx,0.65)*tint*lerp(0.76,1.0,smoothstep(0.0,110.0,World.z));"),
        {{TEXT("Color"), Color},
         {TEXT("Center"), Expression<UMaterialExpressionObjectPositionWS>(Material)},
         {TEXT("World"), Expression<UMaterialExpressionWorldPosition>(Material)}});

    Data->BaseColor.Connect(0, Palette);
    Data->Normal.Connect(0, Normal);
    Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), 0.82f));
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateInteriorMaster(UMaterialInterface* Source)
{
    // Storefront display window: crisp warmly lit shop interior behind glossy Fresnel glazing!
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    auto* Color = Texture(Material, Source, TEXT("BaseColorTexture"), SAMPLERTYPE_Color);
    auto* Fresnel = Expression<UMaterialExpressionFresnel>(Material);
    Fresnel->Exponent = 3.5f;
    Fresnel->BaseReflectFraction = 0.04f;
    auto* Data = Material->GetEditorOnlyData();

    // Attenuate interior visibility slightly at grazing angles where glass reflects the street/sky
    auto* BaseOut = CustomNode(Material, CMOT_Float3,
        TEXT("return Color * lerp(0.82, 0.16, saturate(Fres * 0.85));"),
        {{TEXT("Color"), Color}, {TEXT("Fres"), Fresnel}});
    auto* EmissiveOut = CustomNode(Material, CMOT_Float3,
        TEXT("return Color * Emit * lerp(1.0, 0.25, saturate(Fres * 0.80));"),
        {{TEXT("Color"), Color}, {TEXT("Emit"), Scalar(Material, TEXT("InteriorEmission"), 0.6f)}, {TEXT("Fres"), Fresnel}});

    Data->BaseColor.Connect(0, BaseOut);
    Data->EmissiveColor.Connect(0, EmissiveOut);
    Data->Roughness.Connect(0, Scalar(Material, TEXT("GlassRoughness"), 0.045f));
    Data->Specular.Connect(0, Scalar(Material, TEXT("GlassSpecular"), 0.92f));
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateLampGlowMaster()
{
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    auto* Data = Material->GetEditorOnlyData();

    auto* Base = Expression<UMaterialExpressionConstant3Vector>(Material);
    Base->Constant = FLinearColor(0.88f, 0.84f, 0.74f);
    auto* GlowColor = VectorParam(Material, TEXT("LampColor"), FLinearColor(1.0f, 0.70f, 0.34f));
    auto* GlowIntensity = Scalar(Material, TEXT("LampGlow"), 0.0f);

    Data->BaseColor.Connect(0, Base);
    Data->EmissiveColor.Connect(0, Multiply(Material, GlowColor, GlowIntensity));
    Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), 0.16f));
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* CreateSkyDomeMaster(UTextureCube* DefaultCube)
{
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_Unlit);
    Material->TwoSided = true;
    Material->bIsSky = false;
    auto* Data = Material->GetEditorOnlyData();

    auto* World = Expression<UMaterialExpressionWorldPosition>(Material);
    auto* Cam = Expression<UMaterialExpressionCameraPositionWS>(Material);
    auto* Yaw = Scalar(Material, TEXT("SkyYaw"), 0.0f);
    auto* Dir = CustomNode(Material, CMOT_Float3,
        TEXT("float3 d = normalize(World - Cam);\n")
        TEXT("float c = cos(Yaw); float s = sin(Yaw);\n")
        TEXT("return float3(d.x*c - d.y*s, d.x*s + d.y*c, max(d.z, -0.04));"),
        {{TEXT("World"), World}, {TEXT("Cam"), Cam}, {TEXT("Yaw"), Yaw}});

    auto* Cube = Expression<UMaterialExpressionTextureSampleParameterCube>(Material);
    Cube->ParameterName = TEXT("SkyCubemap");
    Cube->Texture = DefaultCube;
    Cube->SamplerType = SAMPLERTYPE_LinearColor;
    Cube->Coordinates.Connect(0, Dir);

    auto* Exposure = Scalar(Material, TEXT("SkyExposure"), 1.0f);
    auto* Tint = VectorParam(Material, TEXT("SkyTint"), FLinearColor::White);
    auto* HorizonColor = VectorParam(Material, TEXT("HorizonColor"), FLinearColor(0.65f, 0.74f, 0.84f));
    auto* HorizonMix = Scalar(Material, TEXT("HorizonMix"), 0.25f);

    auto* FinalSky = CustomNode(Material, CMOT_Float3,
        TEXT("float3 d = normalize(World - Cam);\n")
        TEXT("float3 sky = Cube * Exp * Tint;\n")
        TEXT("float h = 1.0 - smoothstep(0.0, 0.24, saturate(d.z));\n")
        TEXT("return lerp(sky, HorCol * Exp, h * saturate(HorMix));"),
        {{TEXT("World"), World}, {TEXT("Cam"), Cam}, {TEXT("Cube"), Cube},
         {TEXT("Exp"), Exposure}, {TEXT("Tint"), Tint},
         {TEXT("HorCol"), HorizonColor}, {TEXT("HorMix"), HorizonMix}});

    Data->EmissiveColor.Connect(0, FinalSky);
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}
}

void FCityNavMaterials::Apply(AUsdStageActor* Stage, const FJsonObject& Options)
{
    DetailTextures.Reset();
    AnimatedMaterials.Reset();

    // Pin all textures on imported stage components so first-frame renders never show blurry mips.
    TArray<AActor*> StageActors;
    Stage->GetAttachedActors(StageActors, true, true);
    StageActors.Add(Stage);
    for (auto* Actor : StageActors)
    {
        TInlineComponentArray<UMeshComponent*> Components(Actor);
        for (auto* Mesh : Components)
        {
            for (int32 Slot = 0; Slot < Mesh->GetNumMaterials(); ++Slot)
            {
                if (auto* Surface = Mesh->GetMaterial(Slot))
                {
                    for (const TCHAR* Name : {TEXT("BaseColorTexture"), TEXT("NormalTexture"), TEXT("RoughnessTexture")})
                    {
                        UTexture* Map = nullptr;
                        if (Surface->GetTextureParameterValue(FMaterialParameterInfo(Name), Map))
                        {
                            TrackTexture(Map);
                        }
                    }
                }
            }
        }
    }

    const TArray<TSharedPtr<FJsonValue>>* Profiles = nullptr;
    if (!Options.TryGetArrayField(TEXT("materialProfiles"), Profiles))
    {
        return;
    }

    TMap<UMaterialInterface*, UMaterialInterface*> Replacements;
    for (const auto& Profile : *Profiles)
    {
        const auto& Data = *Profile->AsObject();
        const FString Kind = Data.GetStringField(TEXT("kind"));
        for (auto* Asset : Stage->GetGeneratedAssets(Data.GetStringField(TEXT("path"))))
        {
            auto* Source = Cast<UMaterialInterface>(Asset);
            if (!Source || Replacements.Contains(Source))
            {
                continue;
            }
            if (Kind == TEXT("texture-only"))
            {
                for (const TCHAR* Name : {TEXT("BaseColorTexture"), TEXT("NormalTexture"), TEXT("RoughnessTexture")})
                {
                    UTexture* Map = nullptr;
                    if (Source->GetTextureParameterValue(FMaterialParameterInfo(Name), Map))
                    {
                        TrackTexture(Map);
                    }
                }
                continue;
            }
            if (Kind == TEXT("water"))
            {
                if (!Water.IsValid()) Water.Reset(CreateWaterMaster());
                auto* Instance = UMaterialInstanceDynamic::Create(Water.Get(), Stage);
                AnimatedMaterials.Add(Instance);
                Replacements.Add(Source, Instance);
                continue;
            }
            if (Kind == TEXT("lamp-glow"))
            {
                if (!LampGlow.IsValid()) LampGlow.Reset(CreateLampGlowMaster());
                auto* Instance = UMaterialInstanceDynamic::Create(LampGlow.Get(), Stage);
                double Glow = 0.0;
                Data.TryGetNumberField(TEXT("glow"), Glow);
                Instance->SetScalarParameterValue(TEXT("LampGlow"), Glow);
                Replacements.Add(Source, Instance);
                continue;
            }
            if (Kind == TEXT("glass"))
            {
                if (!Glass.IsValid()) Glass.Reset(CreateArchGlassMaster());
                auto* Instance = UMaterialInstanceDynamic::Create(Glass.Get(), Stage);
                const TArray<TSharedPtr<FJsonValue>>* TintArr = nullptr;
                if (Data.TryGetArrayField(TEXT("tint"), TintArr) && TintArr->Num() >= 3)
                {
                    Instance->SetVectorParameterValue(TEXT("SurfaceTint"), FLinearColor(
                        (*TintArr)[0]->AsNumber(), (*TintArr)[1]->AsNumber(), (*TintArr)[2]->AsNumber()));
                }
                double Glow = 0.0, Office = 0.0, Rough = 0.055;
                Data.TryGetNumberField(TEXT("nightGlow"), Glow);
                Data.TryGetNumberField(TEXT("officeMode"), Office);
                Data.TryGetNumberField(TEXT("roughness"), Rough);
                Instance->SetScalarParameterValue(TEXT("NightWindowGlow"), Glow);
                Instance->SetScalarParameterValue(TEXT("OfficeMode"), Office);
                Instance->SetScalarParameterValue(TEXT("SurfaceRoughness"), Rough);
                Replacements.Add(Source, Instance);
                continue;
            }

            UTexture* BaseColor = nullptr;
            UTexture* Normal = nullptr;
            if (Kind == TEXT("interior"))
            {
                if (!Source->GetTextureParameterValue(FMaterialParameterInfo(TEXT("BaseColorTexture")), BaseColor) || !BaseColor)
                {
                    continue;
                }
                TrackTexture(BaseColor);
                if (!Interiors.IsValid()) Interiors.Reset(CreateInteriorMaster(Source));
                auto* Instance = UMaterialInstanceDynamic::Create(Interiors.Get(), Stage);
                Instance->CopyMaterialUniformParameters(Source);
                Instance->SetScalarParameterValue(TEXT("BaseColorUVIndex"), 0);
                Instance->SetScalarParameterValue(TEXT("InteriorEmission"), Data.GetNumberField(TEXT("emission")));
                Replacements.Add(Source, Instance);
                continue;
            }

            if (!Source->GetTextureParameterValue(FMaterialParameterInfo(TEXT("BaseColorTexture")), BaseColor)
                || !BaseColor || !Source->GetTextureParameterValue(FMaterialParameterInfo(TEXT("NormalTexture")), Normal)
                || !Normal)
            {
                continue;
            }
            TrackTexture(BaseColor);
            TrackTexture(Normal);

            TStrongObjectPtr<UMaterial>* Parent = nullptr;
            if (Kind == TEXT("foliage"))
            {
                if (!Foliage.IsValid()) Foliage.Reset(CreateFoliageMaster(Source));
                Parent = &Foliage;
            }
            else if (Kind == TEXT("facade"))
            {
                if (!Facade.IsValid()) Facade.Reset(CreateBistroFacadeMaster(Source));
                Parent = &Facade;
            }
            else if (Kind == TEXT("urban-wall"))
            {
                if (!UrbanWall.IsValid()) UrbanWall.Reset(CreateUrbanWallMaster(Source));
                Parent = &UrbanWall;
            }
            else if (Kind == TEXT("grass"))
            {
                if (!Grass.IsValid()) Grass.Reset(CreateGrassMaster(Source));
                Parent = &Grass;
            }
            else // "paving" or "snow" -> unified physical paving master
            {
                if (!Paving.IsValid()) Paving.Reset(CreatePavingMaster(Source));
                Parent = &Paving;
            }

            auto* Instance = UMaterialInstanceDynamic::Create(Parent->Get(), Stage);
            Instance->CopyMaterialUniformParameters(Source);
            const TArray<TSharedPtr<FJsonValue>>* TintArr = nullptr;
            if (Data.TryGetArrayField(TEXT("tint"), TintArr) && TintArr->Num() >= 3)
            {
                Instance->SetVectorParameterValue(TEXT("SurfaceTint"),
                    FLinearColor((*TintArr)[0]->AsNumber(), (*TintArr)[1]->AsNumber(), (*TintArr)[2]->AsNumber()));
            }
            double LuminanceMask = 0.0, SnowWeight = 0.0, Wetness = 0.0, PuddleCov = 0.0, RainInt = 0.0;
            Data.TryGetNumberField(TEXT("luminanceMask"), LuminanceMask);
            Data.TryGetNumberField(TEXT("snowWeight"), SnowWeight);
            Data.TryGetNumberField(TEXT("wetness"), Wetness);
            Data.TryGetNumberField(TEXT("puddleCoverage"), PuddleCov);
            Data.TryGetNumberField(TEXT("rainIntensity"), RainInt);
            Instance->SetScalarParameterValue(TEXT("LuminanceMask"), LuminanceMask);
            Instance->SetScalarParameterValue(TEXT("SnowWeight"), SnowWeight);
            Instance->SetScalarParameterValue(TEXT("Wetness"), Wetness);
            Instance->SetScalarParameterValue(TEXT("PuddleCoverage"), PuddleCov);
            Instance->SetScalarParameterValue(TEXT("RainIntensity"), RainInt);
            double RoughLow = 0.55, RoughHigh = 0.85, SurfRough = 0.80, SurfMetal = 0.0;
            if (Data.TryGetNumberField(TEXT("roughnessLow"), RoughLow))
            {
                Instance->SetScalarParameterValue(TEXT("RoughnessLow"), RoughLow);
            }
            if (Data.TryGetNumberField(TEXT("roughnessHigh"), RoughHigh))
            {
                Instance->SetScalarParameterValue(TEXT("RoughnessHigh"), RoughHigh);
            }
            if (Data.TryGetNumberField(TEXT("roughness"), SurfRough))
            {
                Instance->SetScalarParameterValue(TEXT("SurfaceRoughness"), SurfRough);
            }
            if (Data.TryGetNumberField(TEXT("metallic"), SurfMetal))
            {
                Instance->SetScalarParameterValue(TEXT("SurfaceMetallic"), SurfMetal);
            }
            if (Kind == TEXT("paving") && RainInt > 0.05)
            {
                AnimatedMaterials.Add(Instance);
            }
            Replacements.Add(Source, Instance);
        }
    }

    for (auto* Actor : StageActors)
    {
        TInlineComponentArray<UMeshComponent*> Components(Actor);
        for (auto* Mesh : Components)
        {
            for (int32 Slot = 0; Slot < Mesh->GetNumMaterials(); ++Slot)
            {
                if (auto* const* Replacement = Replacements.Find(Mesh->GetMaterial(Slot)))
                {
                    Mesh->SetMaterial(Slot, *Replacement);
                }
            }
        }
    }
    UE_LOG(LogTemp, Display, TEXT("CityNav native materials: %d replacements from %d profiles (%d pinned textures)"),
        Replacements.Num(), Profiles->Num(), DetailTextures.Num());
}

void FCityNavMaterials::TrackTexture(UTexture* Texture)
{
    if (auto* Map = Cast<UTexture2D>(Texture))
    {
        if (!FMath::IsPowerOfTwo(Map->Source.GetSizeX()) || !FMath::IsPowerOfTwo(Map->Source.GetSizeY()))
        {
            if (Map->PowerOfTwoMode != ETexturePowerOfTwoSetting::StretchToPowerOfTwo)
            {
                Map->PowerOfTwoMode = ETexturePowerOfTwoSetting::StretchToPowerOfTwo;
                Map->PostEditChange();
            }
        }
        Map->NeverStream = true;
        DetailTextures.AddUnique(Map);
    }
}

void FCityNavMaterials::UpdateStreaming()
{
    for (const auto& Texture : DetailTextures)
    {
        if (auto* Map = Texture.Get())
        {
            Map->SetForceMipLevelsToBeResident(2.f);
        }
    }
}

void FCityNavMaterials::WarmStreaming()
{
    UpdateStreaming();
    for (const auto& Texture : DetailTextures)
    {
        if (auto* Map = Texture.Get())
        {
            Map->WaitForStreaming();
            Map->StreamIn(Map->GetNumMips(), true);
        }
    }
    for (const auto& Texture : DetailTextures)
    {
        if (auto* Map = Texture.Get())
        {
            Map->WaitForStreaming();
        }
    }
}

void FCityNavMaterials::UpdateTime(double Seconds)
{
    for (const auto& Mat : AnimatedMaterials)
    {
        if (auto* Instance = Mat.Get())
        {
            Instance->SetScalarParameterValue(TEXT("WeatherTime"), static_cast<float>(Seconds));
        }
    }
}

UMaterialInstanceDynamic* FCityNavMaterials::CreateSkyDome(UObject* Outer, UTextureCube* Cubemap)
{
    if (!SkyDome.IsValid())
    {
        SkyDome.Reset(CreateSkyDomeMaster(Cubemap));
    }
    auto* Instance = UMaterialInstanceDynamic::Create(SkyDome.Get(), Outer);
    if (Cubemap)
    {
        Instance->SetTextureParameterValue(TEXT("SkyCubemap"), Cubemap);
    }
    return Instance;
}

UMaterialInstanceDynamic* FCityNavMaterials::CreateWeather(UObject* Outer, bool bSnow, float Wind,
    const FVector& Size, float RainGlow)
{
    if (!Weather.IsValid())
    {
        auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
        Weather.Reset(Material);
        Material->SetShadingModel(MSM_DefaultLit);
        Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
        auto* Snow = Scalar(Material, TEXT("Snow"), 0.0f);
        auto* Color = Expression<UMaterialExpressionLinearInterpolate>(Material);
        auto* RainColor = Expression<UMaterialExpressionConstant3Vector>(Material);
        RainColor->Constant = FLinearColor(0.32f, 0.38f, 0.46f);
        auto* SnowColor = Expression<UMaterialExpressionConstant3Vector>(Material);
        SnowColor->Constant = FLinearColor(0.88f, 0.92f, 0.97f);
        Color->A.Connect(0, RainColor);
        Color->B.Connect(0, SnowColor);
        Color->Alpha.Connect(0, Snow);
        Material->GetEditorOnlyData()->BaseColor.Connect(0, Color);

        // Subtle emissive catch so rain streaks & snow flakes read clearly against night/storm skies
        auto* Emit = Multiply(Material, Color, Scalar(Material, TEXT("RainGlow"), 0.25f));
        Material->GetEditorOnlyData()->EmissiveColor.Connect(0, Emit);

        auto* XY = Expression<UMaterialExpressionAppendVector>(Material);
        auto* XYZ = Expression<UMaterialExpressionAppendVector>(Material);
        for (int32 Axis = 0; Axis < 3; ++Axis)
        {
            auto* Seed = Expression<UMaterialExpressionPerInstanceCustomData>(Material);
            Seed->DataIndex = Axis;
            if (Axis == 0) XY->A.Connect(0, Seed);
            else if (Axis == 1) XY->B.Connect(0, Seed);
            else XYZ->B.Connect(0, Seed);
        }
        XYZ->A.Connect(0, XY);
        auto* Eye = Expression<UMaterialExpressionVectorParameter>(Material);
        Eye->ParameterName = TEXT("WeatherEye");
        auto* OldEye = Expression<UMaterialExpressionVectorParameter>(Material);
        OldEye->ParameterName = TEXT("PreviousWeatherEye");
        auto* EyeForVelocity = Expression<UMaterialExpressionPreviousFrameSwitch>(Material);
        EyeForVelocity->CurrentFrame.Connect(0, Eye);
        EyeForVelocity->PreviousFrame.Connect(0, OldEye);
        auto* Time = Expression<UMaterialExpressionPreviousFrameSwitch>(Material);
        Time->CurrentFrame.Connect(0, Scalar(Material, TEXT("WeatherTime"), 0.0f));
        Time->PreviousFrame.Connect(0, Scalar(Material, TEXT("PreviousWeatherTime"), 0.0f));
        auto* Volume = Expression<UMaterialExpressionVectorParameter>(Material);
        Volume->ParameterName = TEXT("WeatherSize");
        Volume->DefaultValue = FLinearColor(26, 26, 8);
        auto* Offset = CustomNode(Material, CMOT_Float3,
            TEXT("float flutter = Snow * sin(Time * 2.1 + Seed.x * 1.7 + Seed.y * 1.3) * 0.35;\n")
            TEXT("float3 p = Seed + float3(Time * Wind * 4.5 + flutter, flutter * 0.6, -Time * lerp(8.5, 1.35, Snow));\n")
            TEXT("p.xy += Size.xy * 0.5 - Eye.xy;\n")
            TEXT("return (p - floor(p / Size) * Size - Seed) * 100.0;\n"),
            {{TEXT("Seed"), XYZ}, {TEXT("Eye"), EyeForVelocity}, {TEXT("Time"), Time},
             {TEXT("Wind"), Scalar(Material, TEXT("Wind"), 0.0f)},
             {TEXT("Snow"), Snow}, {TEXT("Size"), Volume}});
        Material->GetEditorOnlyData()->WorldPositionOffset.Connect(0, Offset);
        Material->PreEditChange(nullptr);
        Material->PostEditChange();
    }
    auto* Instance = UMaterialInstanceDynamic::Create(Weather.Get(), Outer);
    Instance->SetScalarParameterValue(TEXT("Snow"), bSnow ? 1.f : 0.f);
    Instance->SetScalarParameterValue(TEXT("Wind"), Wind);
    Instance->SetScalarParameterValue(TEXT("RainGlow"), RainGlow);
    Instance->SetVectorParameterValue(TEXT("WeatherSize"), FLinearColor(Size.X, Size.Y, Size.Z));
    return Instance;
}
