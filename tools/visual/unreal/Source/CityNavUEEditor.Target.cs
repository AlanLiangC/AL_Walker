using UnrealBuildTool;
using System.Collections.Generic;

public class CityNavUEEditorTarget : TargetRules
{
    public CityNavUEEditorTarget(TargetInfo target) : base(target)
    {
        Type = TargetType.Editor;
        DefaultBuildSettings = BuildSettingsVersion.Latest;
        IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
        ExtraModuleNames.Add("CityNavUE");
    }
}
