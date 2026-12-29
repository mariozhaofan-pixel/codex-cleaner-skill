using System;
using System.Runtime.InteropServices;
[ComImport,Guid("947AAB5F-0A5C-4C13-B4D6-4BF7836FC9F8"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
interface IFileOperation {
 void Advise(IntPtr s,out uint cookie); void Unadvise(uint c); void SetOperationFlags(uint flags);
 void SetProgressMessage(IntPtr a); void SetProgressDialog(IntPtr a); void SetProperties(IntPtr a); void SetOwnerWindow(IntPtr h);
 void ApplyPropertiesToItem(IntPtr a); void ApplyPropertiesToItems(IntPtr a);
 void RenameItem(IntPtr a,IntPtr b,IntPtr c); void RenameItems(IntPtr a,IntPtr b);
 void MoveItem(IntPtr a,IntPtr b,IntPtr c,IntPtr d); void MoveItems(IntPtr a,IntPtr b);
 void CopyItem(IntPtr a,IntPtr b,IntPtr c,IntPtr d); void CopyItems(IntPtr a,IntPtr b);
 void DeleteItem(IntPtr item,[MarshalAs(UnmanagedType.Interface)] RecycleSink sink);
 void DeleteItems(IntPtr a); void NewItem(IntPtr a,uint b,IntPtr c,IntPtr d,IntPtr e);
 void PerformOperations(); void GetAnyOperationsAborted([MarshalAs(UnmanagedType.Bool)] out bool b);
}
[ComVisible(true),Guid("04B0F1A7-9490-44BC-96E1-4296A31252E2"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface RecycleSink {
 void StartOperations(); void FinishOperations(int h);
 void PreRenameItem(uint f,IntPtr a,IntPtr b); void PostRenameItem(uint f,IntPtr a,IntPtr b,int h,IntPtr c);
 void PreMoveItem(uint f,IntPtr a,IntPtr b,IntPtr c); void PostMoveItem(uint f,IntPtr a,IntPtr b,IntPtr c,int h,IntPtr d);
 void PreCopyItem(uint f,IntPtr a,IntPtr b,IntPtr c); void PostCopyItem(uint f,IntPtr a,IntPtr b,IntPtr c,int h,IntPtr d);
 [PreserveSig] int PreDeleteItem(uint f,IntPtr a); void PostDeleteItem(uint f,IntPtr a,int h,IntPtr c);
 void PreNewItem(uint f,IntPtr a,IntPtr b); void PostNewItem(uint f,IntPtr a,IntPtr b,IntPtr c,uint d,int h,IntPtr e);
 void UpdateProgress(uint total,uint done); void ResetTimer(); void PauseTimer(); void ResumeTimer();
}
[ComVisible(true),ClassInterface(ClassInterfaceType.None)]
public class RecycleGuard : RecycleSink {
 public int Called=0, Result=-1;
 public void StartOperations(){} public void FinishOperations(int h){}
 public void PreRenameItem(uint f,IntPtr a,IntPtr b){} public void PostRenameItem(uint f,IntPtr a,IntPtr b,int h,IntPtr c){}
 public void PreMoveItem(uint f,IntPtr a,IntPtr b,IntPtr c){} public void PostMoveItem(uint f,IntPtr a,IntPtr b,IntPtr c,int h,IntPtr d){}
 public void PreCopyItem(uint f,IntPtr a,IntPtr b,IntPtr c){} public void PostCopyItem(uint f,IntPtr a,IntPtr b,IntPtr c,int h,IntPtr d){}
 // TSF_DELETE_RECYCLE_IF_POSSIBLE must be present. Abort any other delete.
 public int PreDeleteItem(uint f,IntPtr a){Called++;return (f & 0x80)!=0 ? 0 : unchecked((int)0x80004004);}
 public void PostDeleteItem(uint f,IntPtr a,int h,IntPtr c){Result=h;}
 public void PreNewItem(uint f,IntPtr a,IntPtr b){} public void PostNewItem(uint f,IntPtr a,IntPtr b,IntPtr c,uint d,int h,IntPtr e){}
 public void UpdateProgress(uint total,uint done){} public void ResetTimer(){} public void PauseTimer(){} public void ResumeTimer(){}
}
public static class RecycleBin {
 [DllImport("shell32.dll",CharSet=CharSet.Unicode,PreserveSig=false)] static extern void SHCreateItemFromParsingName(string p,IntPtr ctx,ref Guid id,out IntPtr item);
 public static void Move(string p){
  var op=(IFileOperation)Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("3AD05575-8857-4850-9277-11B85BDB8E09")));
  var id=new Guid("43826D1E-E718-42EE-BC55-A1E261C37BFE"); IntPtr item=IntPtr.Zero;
  var sink=new RecycleGuard();
  try {
    SHCreateItemFromParsingName(p,IntPtr.Zero,ref id,out item);
    // FOFX_RECYCLEONDELETE | FOFX_EARLYFAILURE, no silent permanent fallback.
    op.SetOperationFlags(0x00080000|0x00100000|0x0400|0x0040|0x0004|0x4000|0x2000);
    op.DeleteItem(item,sink);
    op.PerformOperations();
    bool aborted; op.GetAnyOperationsAborted(out aborted);
    if(aborted||sink.Called==0||sink.Result<0)throw new Exception("Aborted or declined, result="+sink.Result);
  } finally {if(item!=IntPtr.Zero)Marshal.Release(item);Marshal.FinalReleaseComObject(op);}
 }
}
