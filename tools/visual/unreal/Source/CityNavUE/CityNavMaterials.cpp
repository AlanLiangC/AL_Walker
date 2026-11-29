#include "CityNavMaterials.h"

#include "Components/MeshComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/Texture.h"
#include "Engine/Texture2D.h"
#include "Materials/Material.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Materials/MaterialExpressionComponentMask.h"
#include "Materials/MaterialExpressionAppendVector.h"
#include "Materials/MaterialExpressionConstant3Vector.h"
#include "Materials/MaterialExpressionCustom.h"
#include "Materials/MaterialExpressionLinearInterpolate.h"
#include "Materials/MaterialExpressionMultiply.h"
#include "Materials/MaterialExpressionObjectPositionWS.h"
#include "Materials/MaterialExpressionPerInstanceCustomData.h"
#include "Materials/MaterialExpressionPreviousFrameSwitch.h"
#include "Materials/MaterialExpressionScalarParameter.h"
#include "Materials/MaterialExpressionTextureSampleParameter2D.h"
#include "Materials/MaterialExpressionTextureCoordinate.h"
#include "Materials/MaterialExpressionVectorParameter.h"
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

UMaterialExpressionMultiply* Multiply(UMaterial* Material, UMaterialExpression* A, UMaterialExpression* B)
{
    auto* Result = Expression<UMaterialExpressionMultiply>(Material);
    Result->A.Connect(0, A);
    Result->B.Connect(0, B);
    return Result;
}

UMaterialExpressionTextureSampleParameter2D* Texture(UMaterial* Material, UMaterialInterface* Source,
    const TCHAR* Name, EMaterialSamplerType Sampler)
{
    UTexture* Value = nullptr;
    Source->GetTextureParameterValue(FMaterialParameterInfo(Name), Value);
    auto* Result = Expression<UMaterialExpressionTextureSampleParameter2D>(Material);
    Result->ParameterName = Name;
    Result->Texture = Value;
    Result->SamplerType = Sampler;
    // USD sorts primvars per mesh; authored textures aren't necessarily UV0.
    // Preserve the importer's per-slot choice instead of stretching a lightmap UV.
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

UMaterial* Master(UMaterialInterface* Source, bool bFoliage, bool bFacade, bool bGlass, bool bSnow)
{
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(bFoliage ? MSM_TwoSidedFoliage : MSM_DefaultLit);
    Material->BlendMode = bFoliage ? BLEND_Masked : BLEND_Opaque;
    Material->TwoSided = bFoliage;
    Material->OpacityMaskClipValue = .4f;
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    Material->SetUsageByFlag(MATUSAGE_Nanite, true);
    auto* Data = Material->GetEditorOnlyData();
    auto* Color = Texture(Material, Source, TEXT("BaseColorTexture"), SAMPLERTYPE_Color);
    auto* Normal = Texture(Material, Source, TEXT("NormalTexture"), SAMPLERTYPE_Normal);
    auto* Tint = Expression<UMaterialExpressionVectorParameter>(Material);
    Tint->ParameterName = TEXT("SurfaceTint");
    Tint->DefaultValue = FLinearColor::White;
    Data->BaseColor.Connect(0, Multiply(Material, Color, Tint));
    Data->Normal.Connect(0, Normal);
    if (bFoliage)
    {
        Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), .7f));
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
        Data->OpacityMask.Connect(0, Mask);
        Data->SubsurfaceColor.Connect(0, Multiply(Material, Color, Scalar(Material, TEXT("Transmission"), .3f)));
    }
    else if (bFacade)
    {
        auto* Palette = Expression<UMaterialExpressionCustom>(Material);
        Palette->Inputs.Reset();
        Palette->OutputType = CMOT_Float3;
        // Object bounds supply a stable per-building palette without unique
        // meshes, textures, draw passes or random values tied to frame time.
        Palette->Code = TEXT("float h=frac(sin(dot(floor(Center.xy*0.01),float2(12.9898,78.233)))*43758.5453);\n")
            TEXT("float3 tint=h<0.25?float3(1.12,1.10,1.04):h<0.5?float3(0.85,0.96,1.05):h<0.75?float3(1.02,0.88,0.76):float3(0.75,0.86,0.78);\n")
            TEXT("float y=dot(Color,float3(0.2126,0.7152,0.0722));\n")
            TEXT("return lerp(Color,y.xxx,0.65)*tint*lerp(0.76,1.0,smoothstep(0.0,110.0,World.z));");
        for (const auto& Input : {
            TPair<const TCHAR*, UMaterialExpression*>(TEXT("Color"), Color),
            {TEXT("Center"), Expression<UMaterialExpressionObjectPositionWS>(Material)},
            {TEXT("World"), Expression<UMaterialExpressionWorldPosition>(Material)}})
        {
            FCustomInput Field;
            Field.InputName = Input.Key;
            Field.Input.Connect(0, Input.Value);
            Palette->Inputs.Add(Field);
        }
        Data->BaseColor.Connect(0, Palette);
        Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), .82f));
    }
    else if (bGlass)
    {
        // Opaque glazing keeps the existing interior occluder and uses Lumen
        // reflections without a costly translucency pass.
        auto* GlassColor = Expression<UMaterialExpressionConstant3Vector>(Material);
        GlassColor->Constant = FLinearColor(.04, .065, .075);
        auto* FlatNormal = Expression<UMaterialExpressionConstant3Vector>(Material);
        FlatNormal->Constant = FLinearColor(0, 0, 1);
        Data->BaseColor.Connect(0, GlassColor);
        Data->Normal.Connect(0, FlatNormal);
        Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), .09f));
        Data->Specular.Connect(0, Scalar(Material, TEXT("GlassSpecular"), .65f));
    }
    else if (bSnow)
    {
        auto* Coat = Expression<UMaterialExpressionLinearInterpolate>(Material);
        auto* SnowColor = Expression<UMaterialExpressionConstant3Vector>(Material);
        SnowColor->Constant = FLinearColor(.78, .85, .90);
        Coat->A.Connect(0, Color);
        Coat->B.Connect(0, SnowColor);
        Coat->Alpha.Connect(0, Scalar(Material, TEXT("SnowWeight"), 0));
        Data->BaseColor.Connect(0, Coat);
        Data->Roughness.Connect(0, Scalar(Material, TEXT("SurfaceRoughness"), .88f));
    }
    else
    {
        // One shared texture fetch provides metre-scale dry/wet variation. The
        // original albedo/normal UVs continue to align with the authored joints.
        auto* Position = Expression<UMaterialExpressionWorldPosition>(Material);
        auto* XY = Expression<UMaterialExpressionComponentMask>(Material);
        XY->Input.Connect(0, Position);
        XY->R = XY->G = true;
        auto* Scale = Scalar(Material, TEXT("VariationScale"), .0025f);
        auto* Roughness = Texture(Material, Source, TEXT("RoughnessTexture"), SAMPLERTYPE_LinearColor);
        Roughness->Coordinates.Connect(0, Multiply(Material, XY, Scale));
        auto* Range = Expression<UMaterialExpressionLinearInterpolate>(Material);
        Range->A.Connect(0, Scalar(Material, TEXT("RoughnessLow"), .55f));
        Range->B.Connect(0, Scalar(Material, TEXT("RoughnessHigh"), .85f));
        Range->Alpha.Connect(1, Roughness);
        Data->Roughness.Connect(0, Range);
    }
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}

UMaterial* InteriorMaster(UMaterialInterface* Source)
{
    auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
    Material->SetShadingModel(MSM_DefaultLit);
    Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
    auto* Color = Texture(Material, Source, TEXT("BaseColorTexture"), SAMPLERTYPE_Color);
    auto* Data = Material->GetEditorOnlyData();
    Data->BaseColor.Connect(0, Color);
    Data->EmissiveColor.Connect(0, Multiply(Material, Color, Scalar(Material, TEXT("InteriorEmission"), 1)));
    Data->Roughness.Connect(0, Scalar(Material, TEXT("GlassRoughness"), .14f));
    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    return Material;
}
}

void FCityNavMaterials::Apply(AUsdStageActor* Stage, const FJsonObject& Options)
{
    DetailTextures.Reset();
    // The shared USD parent also selects UV channels dynamically. Its road,
    // pavement and facade maps need the same offscreen residency treatment.
    for (const TCHAR* Path : {TEXT("/Materials/Surface_1"), TEXT("/Materials/Surface_2"),
        TEXT("/Materials/Surface_3"), TEXT("/Materials/Surface_4"), TEXT("/Materials/Surface_6"),
        TEXT("/Materials/Surface_28")})
    {
        for (auto* Asset : Stage->GetGeneratedAssets(Path))
        {
            if (auto* Surface = Cast<UMaterialInterface>(Asset))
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
    const TArray<TSharedPtr<FJsonValue>>* Profiles = nullptr;
    if (!Options.TryGetArrayField(TEXT("materialProfiles"), Profiles))
    {
        return;
    }
    TMap<UMaterialInterface*, UMaterialInterface*> Replacements;
    for (const auto& Profile : *Profiles)
    {
        const auto& Data = *Profile->AsObject();
        const bool bFoliage = Data.GetStringField(TEXT("kind")) == TEXT("foliage");
        const bool bFacade = Data.GetStringField(TEXT("kind")) == TEXT("facade");
        const bool bGlass = Data.GetStringField(TEXT("kind")) == TEXT("glass");
        const bool bSnow = Data.GetStringField(TEXT("kind")) == TEXT("snow");
        auto& Parent = bFoliage ? Foliage : bFacade ? Facade : bGlass ? Glass : bSnow ? SnowSurface : Paving;
        for (auto* Asset : Stage->GetGeneratedAssets(Data.GetStringField(TEXT("path"))))
        {
            auto* Source = Cast<UMaterialInterface>(Asset);
            if (!Source || Replacements.Contains(Source))
            {
                continue;
            }
            UTexture* BaseColor = nullptr;
            UTexture* Normal = nullptr;
            if (Data.GetStringField(TEXT("kind")) == TEXT("interior"))
            {
                if (!Source->GetTextureParameterValue(FMaterialParameterInfo(TEXT("BaseColorTexture")), BaseColor) || !BaseColor)
                {
                    continue;
                }
                TrackTexture(BaseColor);
                if (!Interiors.IsValid()) Interiors.Reset(InteriorMaster(Source));
                auto* Instance = UMaterialInstanceDynamic::Create(Interiors.Get(), Stage);
                Instance->CopyMaterialUniformParameters(Source);
                Instance->SetScalarParameterValue(TEXT("BaseColorUVIndex"), 0);
                Instance->SetScalarParameterValue(TEXT("InteriorEmission"), Data.GetNumberField(TEXT("emission")));
                UE_LOG(LogTemp, Display, TEXT("CityNav interior texture: %s"), *BaseColor->GetName());
                Replacements.Add(Source, Instance);
                continue;
            }
            if (Data.GetStringField(TEXT("kind")) == TEXT("texture-only"))
            {
                for (const TCHAR* Name : {TEXT("BaseColorTexture"), TEXT("NormalTexture"), TEXT("RoughnessTexture")})
                {
                    UTexture* Map = nullptr;
                    if (Source->GetTextureParameterValue(FMaterialParameterInfo(Name), Map)) TrackTexture(Map);
                }
                continue;
            }
            if (!Source->GetTextureParameterValue(FMaterialParameterInfo(TEXT("BaseColorTexture")), BaseColor)
                || !BaseColor || !Source->GetTextureParameterValue(FMaterialParameterInfo(TEXT("NormalTexture")), Normal)
                || !Normal)
            {
                continue;
            }
            for (auto* Texture : {BaseColor, Normal})
            {
                TrackTexture(Texture);
            }
            if (Data.GetStringField(TEXT("kind")) == TEXT("texture-only"))
            {
                continue;
            }
            if (!Parent.IsValid())
            {
                Parent.Reset(Master(Source, bFoliage, bFacade, bGlass, bSnow));
            }
            auto* Instance = UMaterialInstanceDynamic::Create(Parent.Get(), Stage);
            Instance->CopyMaterialUniformParameters(Source);
            const auto& Tint = Data.GetArrayField(TEXT("tint"));
            Instance->SetVectorParameterValue(TEXT("SurfaceTint"),
                FLinearColor(Tint[0]->AsNumber(), Tint[1]->AsNumber(), Tint[2]->AsNumber()));
            double LuminanceMask = 0;
            Data.TryGetNumberField(TEXT("luminanceMask"), LuminanceMask);
            Instance->SetScalarParameterValue(TEXT("LuminanceMask"), LuminanceMask);
            double SnowWeight = 0;
            Data.TryGetNumberField(TEXT("snowWeight"), SnowWeight);
            Instance->SetScalarParameterValue(TEXT("SnowWeight"), SnowWeight);
            if (!bFoliage && !bFacade && !bGlass && !bSnow)
            {
                Instance->SetScalarParameterValue(TEXT("RoughnessLow"), Data.GetNumberField(TEXT("roughnessLow")));
                Instance->SetScalarParameterValue(TEXT("RoughnessHigh"), Data.GetNumberField(TEXT("roughnessHigh")));
            }
            Replacements.Add(Source, Instance);
        }
    }
    // Include imported child actors and USD material slots; don't touch traffic
    // signals or dynamic actors, whose materials carry simulator semantics.
    TArray<AActor*> Actors;
    Stage->GetAttachedActors(Actors, true, true);
    Actors.Add(Stage);
    for (auto* Actor : Actors)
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
    UE_LOG(LogTemp, Display, TEXT("CityNav native materials: %d replacements from %d profiles"),
        Replacements.Num(), Profiles->Num());
}

void FCityNavMaterials::TrackTexture(UTexture* Texture)
{
    if (auto* Map = Cast<UTexture2D>(Texture))
    {
        if (!FMath::IsPowerOfTwo(Map->Source.GetSizeX()) || !FMath::IsPowerOfTwo(Map->Source.GetSizeY()))
        {
            // Build normal mip chains without padding or changing UVs.
            if (Map->PowerOfTwoMode != ETexturePowerOfTwoSetting::StretchToPowerOfTwo)
            {
                Map->PowerOfTwoMode = ETexturePowerOfTwoSetting::StretchToPowerOfTwo;
                Map->PostEditChange();
            }
        }
        DetailTextures.AddUnique(Map);
    }
}

void FCityNavMaterials::UpdateStreaming()
{
    // Dynamic UV selection has no reliable static streaming density. Keep just
    // the small set of native street/leaf maps resident while this sensor is active.
    // Other district assets continue to stream normally; pins expire when idle.
    for (const auto& Texture : DetailTextures)
    {
        if (auto* Map = Texture.Get())
        {
            Map->SetForceMipLevelsToBeResident(1.f);
        }
    }
}

void FCityNavMaterials::WarmStreaming()
{
    // Shader compilation can outlast the normal one-second residency request.
    // Complete this small texture set before returning an idle UI's first frame.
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
        if (auto* Map = Texture.Get()) Map->WaitForStreaming();
    }
}

UMaterialInstanceDynamic* FCityNavMaterials::CreateWeather(UObject* Outer, bool bSnow, float Wind, const FVector& Size)
{
    if (!Weather.IsValid())
    {
        auto* Material = NewObject<UMaterial>(GetTransientPackage(), NAME_None, RF_Transient);
        Weather.Reset(Material);
        Material->SetShadingModel(MSM_DefaultLit);
        Material->SetUsageByFlag(MATUSAGE_InstancedStaticMeshes, true);
        auto* Snow = Scalar(Material, TEXT("Snow"), 0);
        auto* Color = Expression<UMaterialExpressionLinearInterpolate>(Material);
        auto* RainColor = Expression<UMaterialExpressionConstant3Vector>(Material);
        RainColor->Constant = FLinearColor(.13, .17, .20);
        auto* SnowColor = Expression<UMaterialExpressionConstant3Vector>(Material);
        SnowColor->Constant = FLinearColor(.8, .84, .88);
        Color->A.Connect(0, RainColor);
        Color->B.Connect(0, SnowColor);
        Color->Alpha.Connect(0, Snow);
        Material->GetEditorOnlyData()->BaseColor.Connect(0, Color);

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
        Time->CurrentFrame.Connect(0, Scalar(Material, TEXT("WeatherTime"), 0));
        Time->PreviousFrame.Connect(0, Scalar(Material, TEXT("PreviousWeatherTime"), 0));
        auto* Volume = Expression<UMaterialExpressionVectorParameter>(Material);
        Volume->ParameterName = TEXT("WeatherSize");
        Volume->DefaultValue = FLinearColor(26, 26, 8);
        auto* Offset = Expression<UMaterialExpressionCustom>(Material);
        Offset->Inputs.Reset();
        Offset->OutputType = CMOT_Float3;
        Offset->Code = TEXT("float3 p=Seed+float3(Time*Wind*4,0,-Time*lerp(7.5,1.3,Snow));\n")
            TEXT("p.xy += Size.xy*0.5-Eye.xy;\n")
            TEXT("return (p-floor(p/Size)*Size-Seed)*100;\n");
        for (const auto& Input : {
            TPair<const TCHAR*, UMaterialExpression*>(TEXT("Seed"), XYZ),
            {TEXT("Eye"), EyeForVelocity}, {TEXT("Time"), Time},
            {TEXT("Wind"), Scalar(Material, TEXT("Wind"), 0)},
            {TEXT("Snow"), Snow}, {TEXT("Size"), Volume}})
        {
            FCustomInput Field;
            Field.InputName = Input.Key;
            Field.Input.Connect(0, Input.Value);
            Offset->Inputs.Add(Field);
        }
        Material->GetEditorOnlyData()->WorldPositionOffset.Connect(0, Offset);
        Material->PreEditChange(nullptr);
        Material->PostEditChange();
    }
    auto* Instance = UMaterialInstanceDynamic::Create(Weather.Get(), Outer);
    Instance->SetScalarParameterValue(TEXT("Snow"), bSnow ? 1.f : 0.f);
    Instance->SetScalarParameterValue(TEXT("Wind"), Wind);
    Instance->SetVectorParameterValue(TEXT("WeatherSize"), FLinearColor(Size.X, Size.Y, Size.Z));
    return Instance;
}
