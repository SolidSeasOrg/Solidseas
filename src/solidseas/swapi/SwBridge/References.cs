// Re-pathing a stored reference: the one way the bridge has SOLIDWORKS write a native document.
//
// replace_reference calls ISldWorks.ReplaceReferencedDocument, which rewrites the referencing
// document's file in place, without opening it in a window; the API help says the document
// must not be open. document_dependencies calls ISldWorks.GetDocumentDependencies2 with the
// search off, which lists each referenced document where the referencing document says it
// was last saved; with the search on, the API sets the process's current directory, which the
// bridge never changes. Neither opens a document in the instance, and neither sets an option.
//
// Before the call: the document is a .sldasm, .slddrw or .sldprt on a drive (a network path
// only with allow_network), a plain file (not a link, not read-only), with no ~$ lock file
// beside it (a SOLIDWORKS somewhere has it open) and not open in this instance under any name;
// the new reference exists and has the old one's extension, as the API requires; and the old
// reference is one of the paths GetDocumentDependencies2 lists. The caller keeps a copy of the
// document first (the PDM stores it as a version) and reads the result back itself: the reply
// says what SOLIDWORKS returned and lists the references before and after, and whether the
// file changed, but the bridge puts nothing back.
using System;
using System.Collections.Generic;
using System.IO;
using SolidWorks.Interop.sldworks;

namespace SolidSeas.SwBridge
{
    static partial class Operations
    {
        static readonly string[] ReferencingExtensions = { ".sldasm", ".slddrw", ".sldprt" };

        static void RegisterReferences(Dictionary<string, Handler> handlers)
        {
            handlers["document_dependencies"] = DocumentDependencies;
            handlers["replace_reference"] = ReplaceReference;
        }

        // Where each document the file refers to was last saved, as GetDocumentDependencies2 gives
        // it with the search off: a name and a full path for each, top level only.
        static List<object> Dependencies(ISldWorks app, string document)
        {
            object raw = app.GetDocumentDependencies2(document, false, false, false);
            List<string> items = new List<string>();
            string[] strings = raw as string[];
            object[] objects = raw as object[];
            if (strings != null) items.AddRange(strings);
            else if (objects != null)
            {
                foreach (object o in objects) items.Add(o as string);
            }
            List<object> list = new List<object>();
            for (int i = 0; i + 1 < items.Count; i += 2)
            {
                Dictionary<string, object> d = new Dictionary<string, object>();
                d["name"] = items[i];
                d["path"] = items[i + 1];
                list.Add(d);
            }
            return list;
        }

        static string Slashed(string path)
        {
            return path == null ? null : path.Replace('/', '\\');
        }

        static bool Lists(List<object> dependencies, string path)
        {
            foreach (object o in dependencies)
            {
                string p = ((Dictionary<string, object>)o)["path"] as string;
                if (p != null && string.Equals(Slashed(p), Slashed(path), StringComparison.OrdinalIgnoreCase)) return true;
            }
            return false;
        }

        // A referencing document named in a request: on a drive (or a network share when allowed),
        // of a type that refers to others, and there.
        static string ReferencingDocument(Args args, bool network)
        {
            string document = args.FullPath("document", network);
            string ext = Path.GetExtension(document).ToLowerInvariant();
            if (Array.IndexOf(ReferencingExtensions, ext) < 0)
                throw new BridgeException("invalid_argument", "document must be a .sldasm, .slddrw or .sldprt file");
            if (!File.Exists(document)) throw new BridgeException("not_found", "no such file: " + document);
            return document;
        }

        static Dictionary<string, object> DocumentDependencies(Args args)
        {
            args.Allow("document", "allow_network");
            ISldWorks app = Require();
            string document = ReferencingDocument(args, args.Bool("allow_network", false));
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["document"] = document;
            d["dependencies"] = Dependencies(app, document);
            return d;
        }

        static Dictionary<string, object> ReplaceReference(Args args)
        {
            args.Allow("document", "old", "new", "allow_network");
            ISldWorks app = Require();
            bool network = args.Bool("allow_network", false);
            string document = ReferencingDocument(args, network);
            string newPath = args.FullPath("new", network);
            // The old reference as the document stores it: matched against the stored paths below,
            // never opened, so it is not normalised.
            string old = args.String("old", null);
            if (string.IsNullOrEmpty(old) || old.Length > 32000 || old.IndexOf('\0') >= 0)
                throw new BridgeException("invalid_argument", "old must be the referenced document's path as stored");
            string oldExt = Path.GetExtension(Slashed(old)).ToLowerInvariant();
            string newExt = Path.GetExtension(newPath).ToLowerInvariant();
            if (oldExt.Length == 0 || oldExt != newExt)
                throw new BridgeException("invalid_argument", "the new reference must be of the same type as the old one (" +
                    (oldExt.Length == 0 ? "no extension" : oldExt) + ")");
            if (!File.Exists(newPath)) throw new BridgeException("not_found", "the new reference does not exist: " + newPath);

            FileAttributes attributes = File.GetAttributes(document);
            if ((attributes & FileAttributes.ReparsePoint) != 0)
                throw new BridgeException("refused", "the document is a link, which is never written through: " + document);
            if ((attributes & FileAttributes.ReadOnly) != 0)
                throw new BridgeException("refused", "the document's file is read-only: " + document);
            string folder = Path.GetDirectoryName(document);
            string lockFile = Path.Combine(folder, "~$" + Path.GetFileName(document));
            if (File.Exists(lockFile))
                throw new BridgeException("refused", "a SOLIDWORKS has the document open (" + lockFile + " is there): close it first");
            // The API needs the document closed; one open in this instance under another name (a
            // junction, a mapped drive, a short name) is the same file.
            if (app.GetOpenDocumentByName(document) != null)
                throw new BridgeException("refused", "the document is open in this SOLIDWORKS instance");
            string identity = Native.FileIdentity(document);
            if (identity == null)
                throw new BridgeException("refused", "cannot tell which file " + document + " is, so it is not changed");
            string clash = OpenDocumentFile(identity);
            if (clash != null)
                throw new BridgeException("refused", "the document is open in this SOLIDWORKS instance as " + clash);

            List<object> before = Dependencies(app, document);
            if (!Lists(before, old))
            {
                Dictionary<string, object> missing = new Dictionary<string, object>();
                missing["dependencies"] = before;
                throw new BridgeException("not_found", "the document stores no reference to " + old, missing);
            }
            long bytesBefore = new FileInfo(document).Length;
            DateTime timeBefore = File.GetLastWriteTimeUtc(document);

            bool replaced = app.ReplaceReferencedDocument(document, old, newPath);

            List<object> after = Dependencies(app, document);
            FileInfo now = new FileInfo(document);
            bool changed = now.Exists && (now.Length != bytesBefore || now.LastWriteTimeUtc != timeBefore);
            Dictionary<string, object> d = new Dictionary<string, object>();
            d["document"] = document;
            d["old"] = old;
            d["new"] = newPath;
            d["replaced"] = replaced;
            d["changed"] = changed;
            d["bytes_before"] = bytesBefore;
            d["bytes"] = now.Exists ? (object)now.Length : null;
            d["before"] = before;
            d["after"] = after;
            if (!replaced)
                throw new BridgeException("replace_failed", "ReplaceReferencedDocument returned false for " + document, d);
            return d;
        }
    }
}
