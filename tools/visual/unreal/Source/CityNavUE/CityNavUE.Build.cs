using UnrealBuildTool;

public class CityNavUE : ModuleRules
{
    public CityNavUE(ReadOnlyTargetRules target) : base(target)
    {
        PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
        PrivateDependencyModuleNames.AddRange(new[] {
            "Core", "CoreUObject", "Engine", "Json", "RenderCore", "RHI", "UnrealEd", "USDStage"
        });
    }
}
